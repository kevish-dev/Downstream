"""Opt-in live smoke test. Media and history stay in a temporary directory."""
import argparse
import asyncio
from pathlib import Path
import subprocess
import tempfile
import time

from . import engine, preview
from .jobs import JobManager
from .models import LocalDownload, UserError, canonical_url


def verify(path: Path, seconds: float) -> str:
    result = engine.verify_media(path, {}, "video")
    if abs(float(result["duration"] or 0) - seconds) > .2:
        raise UserError("Unexpected media duration.")
    decoded = subprocess.run(["ffmpeg", "-v", "error", "-xerror", "-i", str(path),
                              "-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-"],
                             capture_output=True, timeout=60)
    if decoded.returncode:
        raise UserError("Media decoding failed.")
    return f'{result["width"]}×{result["height"]}, {result["video_codec"]} + {result["audio_codec"]}'


async def check_preview(source, start, end, path):
    async with asyncio.timeout(60):
        with path.open("wb") as output:
            async for chunk in preview.play(source, start, end, asyncio.Semaphore(1)):
                output.write(chunk)


def check(link: str) -> None:
    url = canonical_url(link.strip())
    info = engine.inspect_video(url)
    source = info.pop("_source")
    videos = [f for f in info["formats"] if f["kind"] == "video" and (f["has_audio"] or info["best_audio_id"])]
    heights = sorted({f["height"] for f in videos if f["height"]}, reverse=True)
    print("Inspection passed.", info["availability"] or "", "Available heights", heights, flush=True)
    duration = round((info["duration"] or 0) * 1000)
    if duration < 200:
        raise UserError("A known duration of at least 0.2 seconds is required.")
    def describe(track):
        return f"{track.get('format_id')} ({track.get('protocol')}, {track.get('ext')})"

    print("Preview tracks", ", ".join(map(describe, preview.inputs(source))) or "none", flush=True)
    start = min(1000, duration // 4)
    end = min(duration, start + 3000)
    failures = []
    with tempfile.TemporaryDirectory(prefix="downstream-test-") as folder:
        root = Path(folder)
        path = root / "preview.mp4"
        try:
            asyncio.run(check_preview(source, start, end, path))
            print("Preview passed.", verify(path, (end-start)/1000), flush=True)
        except (UserError, TimeoutError, subprocess.TimeoutExpired) as exc:
            failures.append("Preview")
            print("Local preview failed.", str(exc) if isinstance(exc, UserError) else "Timed out.", flush=True)
        manager = JobManager(root / "work", downloads=root / "saved")
        try:
            choices = [("Original", None)]
            if len(heights) > 1:
                lower = next(f for f in videos if f["height"] == heights[1])
                choices.append((f'{lower["height"]}p', lower["id"]))
            for label, ident in choices:
                body = LocalDownload(inspection_id="check", rights_confirmed=True, start_ms=start,
                                     end_ms=end, format_id=ident)
                try:
                    selected = engine.original_selection(body, info)
                    tracks = [f for f in source["formats"] if f.get("format_id") in {selected.format_id, selected.audio_id}]
                    print(label, "tracks", ", ".join(map(describe, tracks)), flush=True)
                    job = manager.submit(selected, info, url, local=True, source=source)
                    deadline = time.monotonic() + 180
                    while job["status"] not in {"completed", "failed", "cancelled"}:
                        if time.monotonic() > deadline:
                            manager.cancel(job["id"])
                            raise UserError("Timed out.")
                        time.sleep(.2)
                        job = manager.get(job["id"])
                    if job["status"] != "completed":
                        raise UserError(job["message"])
                    result = verify(manager.downloads / job["saved_name"], (end-start)/1000)
                    print(label, "download passed.", result, flush=True)
                except (UserError, subprocess.TimeoutExpired) as exc:
                    failures.append(label)
                    print(label, "failed.", str(exc) if isinstance(exc, UserError) else "Timed out.", flush=True)
        finally:
            manager.close()
    if failures:
        raise UserError("Failed checks: " + ", ".join(failures))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("link", help="YouTube video you have permission to download")
    args = parser.parse_args()
    try:
        check(args.link)
    except (ValueError, UserError) as error:
        raise SystemExit(str(error)) from None
