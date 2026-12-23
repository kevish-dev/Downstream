from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import errno
import json
import os
import tempfile
from pathlib import Path
import shutil
import sqlite3
import threading
import time
import uuid

from . import engine
from .models import DownloadRequest, MediaForbidden, UserError

TERMINAL = {"completed", "failed", "cancelled", "interrupted", "expired"}


def timestamp() -> str:
    return datetime.now(timezone.utc).isoformat()


def save_local(source: Path, destination: Path) -> str:
    """Publish only a verified file, without overwriting a previous download."""
    destination.mkdir(parents=True, exist_ok=True)
    staged = None
    try:
        for number in range(10000):
            name = source.name if not number else f"{source.stem} ({number}){source.suffix}"
            target = destination / name
            try:
                os.link(staged or source, target)
            except FileExistsError:
                continue
            except OSError as exc:
                if exc.errno != errno.EXDEV or staged:
                    raise
                # A project on another volume needs a same-volume staging file.
                with tempfile.NamedTemporaryFile(dir=destination, prefix=".downstream-", delete=False) as tmp:
                    staged = Path(tmp.name)
                    with source.open("rb") as src:
                        shutil.copyfileobj(src, tmp, 1024 * 1024)
                try:
                    os.link(staged, target)
                except FileExistsError:
                    continue
            return name
        raise UserError("Too many files with this name in Downloads.")
    finally:
        if staged:
            staged.unlink(missing_ok=True)


class JobManager:
    def __init__(self, root: Path, workers: int = 2, max_bytes: int = 8 * 1024**3, retention: int = 86400,
                 downloads: Path | None = None):
        self.downloads = downloads or Path.home() / "Downloads"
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

    def submit(self, request: DownloadRequest, info: dict, url: str, *,
               local: bool = False, source: dict | None = None) -> dict:
        engine.validate_selection(request, info)
        with self.lock:
            if self.closed:
                raise UserError("The server is shutting down.")
            if sum(j["status"] not in TERMINAL for j in self.list()) >= 20:
                raise UserError("The queue is full. Wait for a download to finish.")
            if shutil.disk_usage(self.root).free < 512 * 1024**2:
                raise UserError("Free at least 512 MB of disk space before starting another download.")
            fmt = next(f for f in info["formats"] if f["id"] == request.format_id)
            if request.start_ms is None and fmt.get("size") and fmt["size"] > self.max_bytes:
                raise UserError("This stream exceeds the configured 8 GiB per-stream limit.")
            ident = uuid.uuid4().hex
            job = {"id": ident, "local": local, "title": info["title"], "uploader": info["uploader"],
                   "thumbnail": info.get("thumbnail"), "url": url, "request": request.model_dump(),
                   "info": info, "format": fmt, "status": "queued", "message": "Waiting for an available download slot",
                   "created_at": timestamp(), "updated_at": timestamp(), "created_epoch": time.time(),
                   "progress": 0, "downloaded": 0, "total": None, "speed": None, "eta": None,
                   "artifacts": [], "verified": None, "attempts": 1}
            self.db.execute("INSERT INTO jobs VALUES (?, ?)", (ident, json.dumps(job)))
            self.db.commit()
            self.events[ident] = threading.Event()
            self.futures[ident] = self.pool.submit(self.run, ident, source)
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

    def retry(self, ident: str, *, from_disk: bool = False) -> dict:
        with self.lock:
            job = self.get(ident)
            if not job:
                raise KeyError(ident)
            if self.closed or job["status"] not in {"failed", "cancelled", "interrupted"}:
                raise UserError("Only failed, cancelled, or interrupted jobs can be retried.")
            if from_disk and not (job.get("local") and job["request"].get("start_ms") is not None
                                  and job["request"].get("output") in {"original", "mp4"}
                                  and job["request"].get("mode") == "video"):
                raise UserError("Only local video clips can be trimmed from disk.")
            if ident in self.processes or ident in self.events:
                raise UserError("The previous attempt is still stopping. Try again in a moment.")
            if sum(j["status"] not in TERMINAL for j in self.list()) >= 20:
                raise UserError("The queue is full. Wait for a download to finish.")
            self.events[ident] = threading.Event()
            result = self.update(ident, status="queued", progress=0, attempts=job["attempts"] + 1,
                                 message="Queued for retry", speed=None, eta=None, from_disk=from_disk,
                                 downloaded=0, total=None)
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
                if job.get("saved_name"):
                    continue
                if job["status"] in TERMINAL - {"expired"} and time.time() - job["created_epoch"] > self.retention and job["id"] not in self.events:
                    shutil.rmtree(self.root / job["id"], ignore_errors=True)
                    self.update(job["id"], status="expired", message="Temporary files expired after 24 hours.", artifacts=[])

    def run(self, ident: str, source: dict | None = None) -> None:
        with self.lock:
            job = self.get(ident)
            cancel = self.events[ident]
        folder = self.root / ident
        folder.mkdir(exist_ok=True)
        request = DownloadRequest(**job["request"])
        local_mp4 = job.get("local", False) and request.output == "mp4"
        last_update = 0.0
        primary = None
        source_duration = None
        from_disk = job.get("from_disk", False)

        def on_line(line: str):
            nonlocal last_update, primary
            if line.startswith("__DS_FILE__"):
                primary = Path(json.loads(line.removeprefix("__DS_FILE__"))).resolve()
            elif line.startswith("out_time_us="):
                elapsed = line.partition("=")[2]
                clip = request.start_ms is not None
                duration_ms = request.end_ms - request.start_ms if clip else (job["info"].get("duration") or 0) * 1000
                if elapsed.isdigit() and duration_ms and not cancel.is_set():
                    percent = int(elapsed) / (10 * duration_ms)
                    self.update(ident, message="Encoding clip" if clip else "Saving MP4",
                                progress=min(99, round(percent, 1)))
            elif line.startswith("__DS_TRANSFER__"):
                value = json.loads(line.removeprefix("__DS_TRANSFER__"))
                if not cancel.is_set():
                    self.update(ident, transfer_engine=value['engine'], message=value['message'])
            elif line.startswith("__DS_STAGE__"):
                if not cancel.is_set():
                    stage = line.removeprefix("__DS_STAGE__")
                    if stage == "processing":
                        self.update(ident, status=stage, message="Processing video and audio", speed=None, eta=None, progress=0)
                    else:
                        self.update(ident, status=stage, message="Downloading selected stream", speed=None, eta=None)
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
                        message = "Downloading temporary source for local trim" if from_disk else "Downloading selected stream"
                        self.update(ident, status="downloading", message=message, progress=round(percent, 1),
                                    downloaded=downloaded, total=total, speed=progress.get("speed"), eta=progress.get("eta"),
                                    connections=progress.get("connections"), transfer_engine=progress.get("engine", "native"))
            elif line.startswith(("[Merger]", "[VideoRemuxer]", "[ExtractAudio]", "[Metadata]", "[SubtitlesConvertor]")):
                with self.lock:
                    if not cancel.is_set():
                        self.update(ident, status="processing", message="Combining video and audio", speed=None, eta=None)

        try:
            if cancel.is_set():
                raise engine.Cancelled()
            self.update(ident, status="downloading", message="Connecting to YouTube")
            def register(proc):
                self.register(ident, proc)

            if from_disk:
                primary, source_duration = engine.trim_from_disk(
                    request, job["info"], job["url"], folder, self.max_bytes, cancel, register, on_line)
            else:
                local_clip = job.get("local") and request.start_ms is not None
                if local_clip and source is None and job["attempts"] > 1:
                    fresh = engine.inspect_video(job["url"])
                    source = fresh.pop("_source", None)
                # Stage full MP4 inputs losslessly so even WebM tracks can be converted locally.
                transfer = request
                if local_mp4 and request.start_ms is None:
                    transfer = request.model_copy(update={"output": "original"})
                command = engine.download_command(transfer, job["info"], job["url"], folder, self.max_bytes)
                try:
                    try:
                        engine.run_process(command, cancel, register, on_line, source=source)
                    except MediaForbidden:
                        raise
                    except UserError as exc:
                        if (not local_clip or not source or "limiting requests" in str(exc)
                                or not engine.clip_tracks(request, job["info"], source)):
                            raise
                        if cancel.is_set():
                            raise engine.Cancelled()
                        self.update(ident, message="Retrying the selected clip with local range reads")
                        primary = engine.local_clip(request, job["info"], source, folder, self.max_bytes,
                                                    cancel, register, on_line)
                except MediaForbidden as rejected:
                    if not local_clip or not source:
                        raise
                    if cancel.is_set():
                        raise engine.Cancelled()
                    # Resolve new media URLs once, directly from the original watch link.
                    self.update(ident, message="Refreshing the video and audio links", progress=0)
                    primary = None
                    try:
                        engine.run_process(command, cancel, register, on_line)
                    except UserError as retry:
                        raise UserError(f"Clip request rejected (HTTP 403). Fresh request: {retry}") from rejected
            if not primary or not primary.is_file() or not primary.is_relative_to(folder):
                raise UserError("The engine did not return a finished media file.")
            if local_mp4 and request.start_ms is None:
                self.update(ident, status="processing", message="Saving MP4", progress=0, speed=None, eta=None)
                encoding = engine.mp4_encoding(job["format"], engine.probe_media(primary))
                # Keep partial exports away from the downloader's resumable source files.
                export = folder / "export"
                export.mkdir(exist_ok=True)
                output = export / primary.with_suffix(".mp4").name
                cmd = ["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-progress", "pipe:1", "-nostats",
                       "-i", str(primary), "-map", "0:v:0", "-map", "0:a:0", *encoding.split(), str(output)]
                engine.run_process(cmd, cancel, register, on_line)
                primary = output
            elif request.output == "mp4-h264" and request.start_ms is None:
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
            verified = engine.verify_media(primary, job["format"], request.mode, require_mp4=local_mp4)
            if request.start_ms is not None:
                end = request.end_ms / 1000
                # YouTube can round the final second up. Trust the measured
                # file duration only for a cut ending at the inspected EOF.
                if (source_duration and request.end_ms == round(job["info"]["duration"] * 1000)
                        and 0 < end - source_duration < 1):
                    end = source_duration
                expected = end - request.start_ms / 1000
                if primary.stat().st_size >= self.max_bytes or abs(float(verified["duration"] or 0) - expected) > 0.15:
                    raise UserError("The clip was incomplete or exceeded the size limit. Try a shorter range or another quality.")
            artifacts = [{"name": primary.name, "size": primary.stat().st_size, "kind": "media"}]
            for file in sorted(folder.iterdir()):
                if file != primary and file.suffix.lower() in {".srt", ".vtt", ".jpg", ".jpeg", ".webp", ".png"}:
                    artifacts.append({"name": file.name, "size": file.stat().st_size, "kind": "subtitle" if file.suffix in {".srt", ".vtt"} else "thumbnail"})
            with self.lock:
                if cancel.is_set():
                    raise engine.Cancelled()
                if job.get("local"):
                    try:
                        saved = save_local(primary, self.downloads)
                    except OSError as exc:
                        raise UserError("Cannot save to Downloads. Check folder permissions and free space.") from exc
                    self.update(ident, status="completed", progress=100, message="Saved to Downloads",
                                saved_name=saved, saved_size=artifacts[0]["size"], artifacts=[],
                                verified=verified, speed=None, eta=None)
                    shutil.rmtree(folder, ignore_errors=True)
                else:
                    self.update(ident, status="completed", progress=100, message="Verified and ready to save",
                                artifacts=artifacts, verified=verified, speed=None, eta=None)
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
        "selection": {key: job["request"].get(key) for key in ("mode", "output", "format_id", "audio_id", "start_ms", "end_ms")}}

