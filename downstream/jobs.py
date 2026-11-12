from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import sqlite3
import threading
import time
import uuid

from . import engine
from .models import DownloadRequest, UserError

TERMINAL = {"completed", "failed", "cancelled", "interrupted", "expired"}


def timestamp() -> str:
    return datetime.now(timezone.utc).isoformat()


class JobManager:
    def __init__(self, root: Path, workers: int = 2, max_bytes: int = 8 * 1024**3, retention: int = 86400):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(self.root / "jobs.sqlite3", check_same_thread=False)
        self.db.execute("CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, data TEXT NOT NULL)")
        self.db.commit()
        self.pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="download")
        self.events: dict[str, threading.Event] = {}
        self.processes = {}
        self.futures = {}
        self.max_bytes = max_bytes
        self.retention = retention
        self.closed = False
        for job in self.list():
            if job["status"] not in TERMINAL:
                self.update(job["id"], status="interrupted", message="The server restarted. Retry to resume available partial streams.")
        self.cleanup()

    def get(self, ident: str) -> dict | None:
        with self.lock:
            row = self.db.execute("SELECT data FROM jobs WHERE id = ?", (ident,)).fetchone()
            return json.loads(row[0]) if row else None

    def list(self) -> list[dict]:
        with self.lock:
            rows = self.db.execute("SELECT data FROM jobs ORDER BY rowid DESC").fetchall()
            return [json.loads(row[0]) for row in rows]

    def update(self, ident: str, **changes) -> dict:
        with self.lock:
            job = self.get(ident)
            if not job:
                raise KeyError(ident)
            job.update(changes, updated_at=timestamp())
            self.db.execute("UPDATE jobs SET data = ? WHERE id = ?", (json.dumps(job), ident))
            self.db.commit()
            return job

    def submit(self, request: DownloadRequest, info: dict, url: str) -> dict:
        engine.validate_selection(request, info)
        with self.lock:
            if self.closed:
                raise UserError("The server is shutting down.")
            if sum(j["status"] not in TERMINAL for j in self.list()) >= 20:
                raise UserError("The queue is full. Wait for a download to finish.")
            if shutil.disk_usage(self.root).free < 512 * 1024**2:
                raise UserError("Free at least 512 MB of disk space before starting another download.")
            fmt = next(f for f in info["formats"] if f["id"] == request.format_id)
            if fmt.get("size") and fmt["size"] > self.max_bytes:
                raise UserError("This stream exceeds the configured 8 GiB per-stream limit.")
            ident = uuid.uuid4().hex
            job = {"id": ident, "title": info["title"], "uploader": info["uploader"],
                   "thumbnail": info.get("thumbnail"), "url": url, "request": request.model_dump(),
                   "info": info, "format": fmt, "status": "queued", "message": "Waiting for an available download slot",
                   "created_at": timestamp(), "updated_at": timestamp(), "created_epoch": time.time(),
                   "progress": 0, "downloaded": 0, "total": None, "speed": None, "eta": None,
                   "artifacts": [], "verified": None, "attempts": 1}
            self.db.execute("INSERT INTO jobs VALUES (?, ?)", (ident, json.dumps(job)))
            self.db.commit()
            self.events[ident] = threading.Event()
            self.futures[ident] = self.pool.submit(self.run, ident)
            return job

    def register(self, ident: str, proc) -> None:
        with self.lock:
            if proc is None:
                self.processes.pop(ident, None)
            else:
                self.processes[ident] = proc
                if self.events[ident].is_set():
                    engine.stop_process(proc)

    def cancel(self, ident: str) -> dict:
        with self.lock:
            job = self.get(ident)
            if not job:
                raise KeyError(ident)
            if job["status"] in TERMINAL:
                return job
            event = self.events.get(ident)
            if event:
                event.set()
            proc = self.processes.get(ident)
            future = self.futures.get(ident)
            if future and future.cancel():
                self.events.pop(ident, None)
                self.futures.pop(ident, None)
            result = self.update(ident, status="cancelled", message="Cancelled. Retry to resume available partial streams.")
        if proc:
            engine.stop_process(proc)
        return result

    def retry(self, ident: str) -> dict:
        with self.lock:
            job = self.get(ident)
            if not job:
                raise KeyError(ident)
            if self.closed or job["status"] not in {"failed", "cancelled", "interrupted"}:
                raise UserError("Only failed, cancelled, or interrupted jobs can be retried.")
            if ident in self.processes or ident in self.events:
                raise UserError("The previous attempt is still stopping. Try again in a moment.")
            if sum(j["status"] not in TERMINAL for j in self.list()) >= 20:
                raise UserError("The queue is full. Wait for a download to finish.")
            self.events[ident] = threading.Event()
            result = self.update(ident, status="queued", progress=0, attempts=job["attempts"] + 1,
                                 message="Queued for retry", speed=None, eta=None)
            self.futures[ident] = self.pool.submit(self.run, ident)
            return result

    def delete(self, ident: str) -> None:
        with self.lock:
            job = self.get(ident)
            if not job:
                raise KeyError(ident)
            if job["status"] not in TERMINAL or ident in self.events:
                raise UserError("Cancel this job and wait for it to stop before deleting it.")
            shutil.rmtree(self.root / ident, ignore_errors=True)
            self.db.execute("DELETE FROM jobs WHERE id = ?", (ident,))
            self.db.commit()

    def cleanup(self) -> None:
        with self.lock:
            for job in self.list():
                if job["status"] in TERMINAL - {"expired"} and time.time() - job["created_epoch"] > self.retention and job["id"] not in self.events:
                    shutil.rmtree(self.root / job["id"], ignore_errors=True)
                    self.update(job["id"], status="expired", message="Temporary files expired after 24 hours.", artifacts=[])

    def run(self, ident: str) -> None:
        with self.lock:
            job = self.get(ident)
            cancel = self.events[ident]
        folder = self.root / ident
        folder.mkdir(exist_ok=True)
        request = DownloadRequest(**job["request"])
        last_update = 0.0
        primary = None

        def on_line(line: str):
            nonlocal last_update, primary
            if line.startswith("__DS_FILE__"):
                primary = Path(json.loads(line.removeprefix("__DS_FILE__"))).resolve()
            elif line.startswith("__DS_TRANSFER__"):
                value = json.loads(line.removeprefix("__DS_TRANSFER__"))
                if not cancel.is_set():
                    self.update(ident, transfer_engine=value['engine'], message=value['message'])
            elif line.startswith("__DS_STAGE__"):
                if not cancel.is_set():
                    stage = line.removeprefix("__DS_STAGE__")
                    self.update(ident, status=stage, message="Merging and preparing your file" if stage == "processing" else "Downloading selected stream", speed=None, eta=None)
            elif line.startswith("__DS_PROGRESS__"):
                now = time.monotonic()
                if now - last_update < 0.5:
                    return
                last_update = now
                progress = json.loads(line.removeprefix("__DS_PROGRESS__"))
                downloaded = progress.get("downloaded_bytes") or 0
                total = progress.get("total_bytes") or progress.get("total_bytes_estimate")
                # This is explicitly the current stream, not a false overall completion percentage.
                percent = min(100, downloaded / total * 100) if total else 0
                if downloaded > self.max_bytes or sum(p.stat().st_size for p in folder.iterdir() if p.is_file()) > 2 * self.max_bytes:
                    raise UserError("This job exceeded its configured download size limit.")
                with self.lock:
                    if not cancel.is_set():
                        self.update(ident, status="downloading", message="Downloading selected stream", progress=round(percent, 1),
                                    downloaded=downloaded, total=total, speed=progress.get("speed"), eta=progress.get("eta"),
                                    connections=progress.get("connections"), transfer_engine=progress.get("engine", "native"))
            elif line.startswith(("[Merger]", "[VideoRemuxer]", "[ExtractAudio]", "[Metadata]", "[SubtitlesConvertor]")):
                with self.lock:
                    if not cancel.is_set():
                        self.update(ident, status="processing", message="Preparing your file without changing the selected quality", speed=None, eta=None)

        try:
            if cancel.is_set():
                raise engine.Cancelled()
            self.update(ident, status="downloading", message="Connecting to YouTube")
            command = engine.download_command(request, job["info"], job["url"], folder, self.max_bytes)
            engine.run_process(command, cancel, lambda p: self.register(ident, p), on_line)
            if not primary or not primary.is_file() or not primary.is_relative_to(folder):
                raise UserError("The engine did not return a finished media file.")
            if request.output == "mp4-h264":
                self.update(ident, status="processing", message="Converting to H.264 + AAC. This may take a while.")
                output = primary.with_suffix(".compatible.mp4")
                cmd = ["ffmpeg", "-nostdin", "-y", "-i", str(primary), "-map", "0:v:0", "-map", "0:a:0",
                       "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p",
                       "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(output)]
                engine.run_process(cmd, cancel, lambda p: self.register(ident, p), lambda _: None)
                primary.unlink()
                primary = output
            if cancel.is_set():
                raise engine.Cancelled()
            self.update(ident, status="verifying", message="Checking the finished video and audio streams")
            verified = engine.verify_media(primary, job["format"], request.mode)
            artifacts = [{"name": primary.name, "size": primary.stat().st_size, "kind": "media"}]
            for file in sorted(folder.iterdir()):
                if file != primary and file.suffix.lower() in {".srt", ".vtt", ".jpg", ".jpeg", ".webp", ".png"}:
                    artifacts.append({"name": file.name, "size": file.stat().st_size, "kind": "subtitle" if file.suffix in {".srt", ".vtt"} else "thumbnail"})
            with self.lock:
                if cancel.is_set():
                    raise engine.Cancelled()
                self.update(ident, status="completed", progress=100, message="Verified and ready to save", artifacts=artifacts, verified=verified, speed=None, eta=None)
        except engine.Cancelled:
            self.update(ident, status="cancelled", message="Cancelled. Retry to resume available partial streams.", speed=None, eta=None)
        except Exception as exc:
            with self.lock:
                if cancel.is_set():
                    self.update(ident, status="cancelled", message="Cancelled", speed=None, eta=None)
                else:
                    message = str(exc) if isinstance(exc, UserError) else "An unexpected engine error occurred. Check dependencies or retry."
                    self.update(ident, status="failed", message=message, speed=None, eta=None)
        finally:
            with self.lock:
                self.events.pop(ident, None)
                self.processes.pop(ident, None)
                self.futures.pop(ident, None)

    def close(self):
        self.closed = True
        for job in self.list():
            if job["status"] not in TERMINAL:
                self.cancel(job["id"])
        self.pool.shutdown(wait=True, cancel_futures=False)
        self.db.close()


def public_job(job: dict) -> dict:
    return {key: value for key, value in job.items() if key not in {"info", "request", "created_epoch"}} | {
        "selection": {key: job["request"].get(key) for key in ("mode", "output", "format_id", "audio_id")}}

