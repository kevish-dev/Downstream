from __future__ import annotations

import asyncio
from collections import defaultdict, deque
from contextlib import asynccontextmanager
import hmac
import hashlib
import os
from pathlib import Path
import secrets
import threading
import time
from urllib.parse import urlparse
import uuid

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import engine
from .jobs import JobManager, public_job
from .models import DownloadRequest, InspectRequest, UserError, canonical_url

STATIC = Path(__file__).parent / "static"


class SessionRequest(BaseModel):
    key: str = Field(max_length=1024)


def create_app(data_dir: Path | None = None) -> FastAPI:
    root = data_dir or Path(os.getenv("DOWNSTREAM_DATA_DIR", ".downstream"))
    configured_key = os.getenv("DOWNSTREAM_API_KEY", "")
    token = configured_key or secrets.token_urlsafe(32)
    inspections = {}
    inspection_lock = threading.Lock()
    inspect_slots = threading.BoundedSemaphore(2)
    rates = defaultdict(deque)
    manager = None

    @asynccontextmanager
    async def lifespan(app):
        nonlocal manager
        manager = JobManager(root)
        app.state.manager = manager
        async def cleanup():
            while True:
                await asyncio.sleep(300)
                await asyncio.to_thread(manager.cleanup)
        task = asyncio.create_task(cleanup())
        yield
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        await asyncio.to_thread(manager.close)

    app = FastAPI(title="Downstream", version="0.1.0", lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)
    hosts = ["localhost", "127.0.0.1", "[::1]"] + [v.strip() for v in os.getenv("DOWNSTREAM_ALLOWED_HOSTS", "").split(",") if v.strip()]
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=hosts)
    allowed_origins = [v.strip().rstrip('/') for v in os.getenv('DOWNSTREAM_ALLOWED_ORIGINS', '').split(',') if v.strip()]
    app.add_middleware(CORSMiddleware, allow_origins=allowed_origins, allow_credentials=False,
                       allow_methods=['GET','POST','DELETE'], allow_headers=['Authorization','Content-Type'])

    @app.middleware("http")
    async def security(request: Request, call_next):
        origin = request.headers.get("origin")
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            if origin and origin != str(request.base_url).rstrip("/") and origin not in allowed_origins:
                return JSONResponse({"detail": "Cross-origin requests are not allowed."}, status_code=403)
            if request.headers.get("sec-fetch-site") == "cross-site" and origin not in allowed_origins:
                return JSONResponse({"detail": "Cross-site requests are not allowed."}, status_code=403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' https://i.ytimg.com https://i1.ytimg.com https://i2.ytimg.com https://i3.ytimg.com https://i4.ytimg.com; style-src 'self'; script-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
        if request.url.path.startswith("/api/") or request.url.path == "/":
            response.headers["Cache-Control"] = "no-store"
        return response

    def authorize(request: Request):
        bearer = request.headers.get("authorization", "").removeprefix("Bearer ")
        candidate = bearer or request.cookies.get("downstream_session", "")
        if not hmac.compare_digest(candidate.encode(), token.encode()):
            raise HTTPException(401, "Enter your server access key to connect.")

    def rate_limit(request: Request, category: str, maximum: int):
        # Bound the number of tracked clients on long-running shared instances.
        if len(rates) > 1000:
            rates.clear()
        bucket = rates[((request.client.host if request.client else "local"), category)]
        now = time.monotonic()
        while bucket and now - bucket[0] >= 60:
            bucket.popleft()
        if len(bucket) >= maximum:
            raise HTTPException(429, "Too many requests. Wait a minute and try again.", headers={"Retry-After": "60"})
        bucket.append(now)

    @app.exception_handler(UserError)
    async def user_error(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=400)

    @app.exception_handler(KeyError)
    async def missing(request, exc):
        return JSONResponse({"detail": "This download was not found."}, status_code=404)

    @app.get("/", response_class=HTMLResponse)
    def home(request: Request):
        response = HTMLResponse((STATIC / "index.html").read_text())
        if not configured_key and request.url.hostname in {"localhost", "127.0.0.1", "::1"}:
            response.set_cookie("downstream_session", token, httponly=True, samesite="strict", secure=request.url.scheme == "https")
        return response

    @app.post("/api/session")
    async def session(body: SessionRequest, request: Request):
        rate_limit(request, "session", 10)
        if not hmac.compare_digest(body.key.encode(), token.encode()):
            raise HTTPException(401, "That access key is incorrect.")
        response = JSONResponse({"ok": True})
        response.set_cookie("downstream_session", token, httponly=True, samesite="strict", secure=request.url.scheme == "https")
        return response

    @app.get("/api/health", dependencies=[Depends(authorize)])
    def health():
        return {"dependencies": engine.dependencies(), "limits": {"workers": 2, "queue": 20, "max_stream_gib": 8, "retention_hours": 24}}

    @app.post("/api/inspect", dependencies=[Depends(authorize)])
    async def inspect(body: InspectRequest, request: Request):
        rate_limit(request, "inspect", 10)
        try:
            url = canonical_url(body.url.strip())
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        if not inspect_slots.acquire(blocking=False):
            raise HTTPException(429, "Two videos are already being inspected. Try again shortly.")
        try:
            info = await asyncio.to_thread(engine.inspect_video, url)
        finally:
            inspect_slots.release()
        ident = uuid.uuid4().hex
        with inspection_lock:
            for key in list(inspections):
                if time.monotonic() - inspections[key][0] > 900:
                    inspections.pop(key)
            if len(inspections) >= 100:
                inspections.pop(next(iter(inspections)))
            inspections[ident] = (time.monotonic(), url, info)
        return {"inspection_id": ident, "url": url, "expires_in": 900, **info}

    @app.post("/api/jobs", status_code=202, dependencies=[Depends(authorize)])
    async def start(body: DownloadRequest, request: Request):
        rate_limit(request, "jobs", 20)
        with inspection_lock:
            record = inspections.get(body.inspection_id)
        if not record or time.monotonic() - record[0] > 900:
            raise HTTPException(410, "This inspection expired. Inspect the link again before downloading.")
        _, url, info = record
        return public_job(manager.submit(body, info, url))

    @app.get("/api/jobs", dependencies=[Depends(authorize)])
    def jobs():
        return {"jobs": [public_job(j) for j in manager.list()]}

    @app.get("/api/jobs/{ident}", dependencies=[Depends(authorize)])
    def get_job(ident: str):
        job = manager.get(ident)
        if not job:
            raise KeyError(ident)
        return public_job(job)

    @app.post("/api/jobs/{ident}/cancel", dependencies=[Depends(authorize)])
    def cancel(ident: str):
        return public_job(manager.cancel(ident))

    @app.post("/api/jobs/{ident}/retry", dependencies=[Depends(authorize)])
    def retry(ident: str):
        return public_job(manager.retry(ident))

    @app.delete("/api/jobs/{ident}", status_code=204, dependencies=[Depends(authorize)])
    def delete(ident: str):
        manager.delete(ident)

    @app.get("/api/jobs/{ident}/files/{index}", dependencies=[Depends(authorize)])
    def file(ident: str, index: int):
        job = manager.get(ident)
        if not job:
            raise KeyError(ident)
        if job["status"] != "completed":
            raise HTTPException(409, "The verified file is not ready or has expired.")
        if index < 0 or index >= len(job["artifacts"]):
            raise HTTPException(404, "File not found.")
        item = job["artifacts"][index]
        path = (manager.root / ident / item["name"]).resolve()
        if not path.is_relative_to(manager.root / ident) or not path.is_file():
            raise HTTPException(410, "This temporary file is no longer available.")
        return FileResponse(path, filename=item["name"], media_type="application/octet-stream")

    @app.post('/api/jobs/{ident}/files/{index}/ticket', dependencies=[Depends(authorize)])
    def ticket(ident: str, index: int):
        job = manager.get(ident)
        if not job or job['status'] != 'completed' or index < 0 or index >= len(job['artifacts']):
            raise HTTPException(404, 'Ready file not found.')
        expires = int(time.time()) + 120
        message = f'{ident}:{index}:{expires}'
        signature = hmac.new(token.encode(), message.encode(), hashlib.sha256).hexdigest()
        return {'url': f'/api/download/{ident}/{index}?expires={expires}&signature={signature}'}

    @app.get('/api/download/{ident}/{index}')
    def ticket_file(ident: str, index: int, expires: int, signature: str):
        message = f'{ident}:{index}:{expires}'
        expected = hmac.new(token.encode(), message.encode(), hashlib.sha256).hexdigest()
        if expires < time.time() or not hmac.compare_digest(expected.encode(), signature.encode()):
            raise HTTPException(403, 'This file link expired. Choose Save file again.')
        return file(ident, index)

    @app.get("/guide")
    def guide():
        return FileResponse(STATIC / "guide.md", media_type="text/plain")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


app = create_app()

