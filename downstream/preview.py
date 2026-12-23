"""Short-lived, seekable preview streams from the inspected YouTube sources."""
from __future__ import annotations

import asyncio
import time
from contextlib import aclosing

from . import engine, ranges

from .models import UserError


def inputs(source: dict | None) -> list[dict]:
    streams = [f for f in (source or {}).get("formats", []) if ranges.direct(f)]
    videos = [f for f in streams if f.get("vcodec") not in (None, "none")
              and f.get("dynamic_range") in (None, "SDR")]
    if not videos:
        return []
    # A lightweight track keeps scrubbing independent of the final resolution.
    video = min(videos, key=lambda f: (abs((f.get("height") or 0) - 360),
                                      f.get("acodec") in (None, "none")))
    if video.get("acodec") not in (None, "none"):
        return [video]
    audio = next((f for f in reversed(streams) if f.get("vcodec") == "none"
                  and f.get("acodec") not in (None, "none")), None)
    return [video, audio] if audio else []


def command(streams: list[dict], start: int, end: int) -> list[str]:
    if not streams:
        raise UserError("No local preview track is available.")
    cmd = ["ffmpeg", "-nostdin", "-loglevel", "error"]
    for item in streams:
        headers = item.get("http_headers") or {}
        safe = "".join(f"{k}: {v}\r\n" for k, v in headers.items()
                       if k.lower() in {"user-agent", "referer", "origin", "accept", "accept-language"}
                       and "\r" not in v and "\n" not in v)
        if safe:
            cmd += ["-headers", safe]
        protocols = "http,tcp" if item["url"].startswith("http://127.0.0.1:") else "https,tls,tcp"
        cmd += ["-protocol_whitelist", protocols, "-rw_timeout", "18000000",
                "-ss", str(start / 1000), "-i", item["url"]]
    return cmd + ["-map", "0:v:0", "-map", f"{len(streams)-1}:a:0", "-t", str((end-start)/1000),
                  "-vf", "scale=-2:min(ih\\,480)", "-c:v", "libx264", "-preset", "ultrafast",
                  "-tune", "zerolatency", "-pix_fmt", "yuv420p", "-crf", "26", "-threads", "2",
                  "-c:a", "aac", "-b:a", "96k", "-f", "mp4", "-movflags", "empty_moov+default_base_moof",
                  "-frag_duration", "250000", "pipe:1"]


async def stream(cmd: list[str], slots: asyncio.Semaphore):
    async with slots:
        proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.PIPE)
        errors = asyncio.create_task(proc.stderr.read())
        received = False
        header = bytearray()
        try:
            while chunk := await proc.stdout.read(65536):
                if not received:
                    # FFmpeg can emit a valid MP4 header even when no frame
                    # makes it through. Wait for actual media before committing.
                    header.extend(chunk)
                    if b"mdat" not in header:
                        if len(header) > 1024 * 1024:
                            raise UserError("No MP4 media fragment was received.")
                        continue
                    chunk = bytes(header)
                    header.clear()
                    received = True
                yield chunk
            code = await proc.wait()
            detail = (await errors).decode(errors="replace")
            if code or not received:
                reason = engine.friendly_error(detail) if detail else "No video data received."
                raise UserError(f"FFmpeg exited with code {code}. {reason}")
        finally:
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass

            async def finish():
                await proc.stdout.read()
                await errors
                await proc.wait()
            await asyncio.shield(finish())


async def play(source, start, end, slots):
    tracks = inputs(source)
    ready = max((f.get("available_at") or 0 for f in tracks), default=0)
    if ready > time.time():
        await asyncio.sleep(max(0, ready - time.time()))
    sent = False
    try:
        async with aclosing(stream(command(tracks, start, end), slots)) as response:
            async for chunk in response:
                sent = True
                yield chunk
    except UserError as exc:
        # Never concatenate two MP4 streams after playback has started.
        if sent or not tracks or "limiting requests" in str(exc):
            raise
        try:
            with ranges.local_tracks(tracks) as local:
                async with aclosing(stream(command(local, start, end), slots)) as response:
                    async for chunk in response:
                        yield chunk
        except UserError as retry:
            raise UserError(f"Direct preview: {exc} Local range read: {retry}") from retry
