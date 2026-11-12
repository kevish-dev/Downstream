from __future__ import annotations

import importlib.metadata
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import threading
from typing import Callable

from .models import DownloadRequest, UserError


class Cancelled(Exception):
    pass


def stop_process(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    try:
        if os.name == "posix":
            os.killpg(proc.pid, signal.SIGTERM)
        else:
            proc.terminate()
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        if os.name == "posix":
            os.killpg(proc.pid, signal.SIGKILL)
        else:
            proc.kill()
        proc.wait(timeout=3)
    except ProcessLookupError:
        pass


def dependencies() -> dict:
    try:
        version = importlib.metadata.version("yt-dlp")
    except importlib.metadata.PackageNotFoundError:
        version = None
    runtime = next((name for name in ("deno", "node", "bun", "qjs") if shutil.which(name)), None)
    return {"yt_dlp": version, "ffmpeg": bool(shutil.which("ffmpeg")),
            "ffprobe": bool(shutil.which("ffprobe")), "js_runtime": runtime, "aria2": bool(shutil.which("aria2c")),
            "ready": bool(version and shutil.which("ffmpeg") and shutil.which("ffprobe") and runtime)}


def base_command() -> list[str]:
    cmd = [sys.executable, "-m", "yt_dlp", "--ignore-config", "--no-playlist",
           "--no-warnings", "--socket-timeout", "20", "--retries", "3",
           "--fragment-retries", "3", "--retry-sleep", "http:exp=1:10", "--no-colors"]
    runtime = dependencies()["js_runtime"]
    if runtime == "node":
        cmd += ["--js-runtimes", "node"]
    elif runtime == "bun":
        cmd += ["--js-runtimes", "bun"]
    elif runtime == "qjs":
        cmd += ["--js-runtimes", "quickjs"]
    return cmd


def friendly_error(raw: str) -> str:
    low = raw.lower()
    if "429" in low or "too many requests" in low:
        return "YouTube is limiting requests. Wait before trying again."
    if "confirm you’re not a bot" in low or "confirm you're not a bot" in low:
        return "YouTube requested a sign-in or bot check. This release supports public videos without account cookies."
    if "private video" in low or "members-only" in low or "sign in" in low or "age" in low and "confirm" in low:
        return "This video requires account access. Private, age-restricted, and members-only videos are outside this release."
    if "403" in low or "forbidden" in low:
        return "YouTube rejected this stream. Try inspecting the link again; the extractor may also need an update."
    if "requested format" in low or "format is not available" in low:
        return "That exact format is no longer available. Inspect the link again to refresh the choices."
    if "unsupported" in low or "not currently supported in container" in low:
        return "The selected codecs cannot use this container. Choose MKV or the MP4 compatibility conversion."
    if "no space" in low or "disk quota" in low:
        return "There is not enough free disk space. Clear completed downloads and try again."
    if "timeout" in low or "timed out" in low or "name resolution" in low or "unable to download" in low:
        return "The network request failed. Check your connection and try again."
    if "unavailable" in low or "removed" in low:
        return "This video is unavailable to the download engine."
    # Do not return extractor logs containing signed URLs, paths, or account data.
    return "The download engine could not complete this request. Refresh the formats, check dependencies, or update yt-dlp."


def normalized_info(info: dict) -> dict:
    formats = []
    seen = set()
    for item in info.get("formats", []):
        ident = str(item.get("format_id", ""))
        video = item.get("vcodec") not in (None, "none")
        audio = item.get("acodec") not in (None, "none")
        if not re.fullmatch(r"[\w.-]{1,64}", ident) or ident in seen or item.get("has_drm") or not (video or audio):
            continue
        seen.add(ident)
        formats.append({"id": ident, "kind": "video" if video else "audio", "has_audio": audio,
                        "width": item.get("width"), "height": item.get("height"), "fps": item.get("fps"),
                        "ext": item.get("ext"), "vcodec": item.get("vcodec"), "acodec": item.get("acodec"),
                        "bitrate": item.get("abr") if not video else item.get("tbr"),
                        "size": item.get("filesize") or item.get("filesize_approx"),
                        "size_estimated": not bool(item.get("filesize")), "language": item.get("language"),
                        "dynamic_range": item.get("dynamic_range"), "note": item.get("format_note", "")})
    # Keep yt-dlp's quality ordering, rather than comparing bitrate across codecs.
    videos = [f for f in formats if f["kind"] == "video"]
    audios = [f for f in formats if f["kind"] == "audio"]
    thumbnail = info.get("thumbnail", "")
    if not re.fullmatch(r"https://(?:i|i\d)\.ytimg\.com/[^\s]+", thumbnail or ""):
        thumbnail = None
    subtitles = []
    for source, entries in (("manual", info.get("subtitles") or {}), ("auto", info.get("automatic_captions") or {})):
        for lang in entries:
            if re.fullmatch(r"[\w.-]{1,32}", lang):
                subtitles.append({"id": f"{source}:{lang}", "language": lang, "source": source})
    return {"video_id": info.get("id"), "title": info.get("title") or "Untitled video",
            "uploader": info.get("uploader") or "Unknown channel", "duration": info.get("duration"),
            "thumbnail": thumbnail, "formats": list(reversed(formats)), "subtitles": subtitles,
            "best_video_id": videos[-1]["id"] if videos else None,
            "best_audio_id": audios[-1]["id"] if audios else None,
            "live": info.get("is_live", False), "availability": info.get("availability")}


def inspect_video(url: str) -> dict:
    if not dependencies()["ready"]:
        raise UserError("Install yt-dlp, FFmpeg, ffprobe, and Node.js or Deno before inspecting a video. See the setup guide.")
    try:
        result = subprocess.run(base_command() + ["--dump-single-json", "--skip-download", "--", url],
                                capture_output=True, text=True, timeout=70)
    except subprocess.TimeoutExpired:
        raise UserError("Inspection timed out. Check your connection and try again.") from None
    if result.returncode:
        raise UserError(friendly_error(result.stderr))
    try:
        info = normalized_info(json.loads(result.stdout))
    except (ValueError, TypeError):
        raise UserError("The engine returned unreadable video information.") from None
    if info["live"]:
        raise UserError("Live broadcasts are outside this release. Try the video once the broadcast has finished processing.")
    if not info["formats"]:
        raise UserError("No downloadable public streams were returned for this video.")
    return info


def validate_selection(request: DownloadRequest, info: dict) -> tuple[dict, dict | None]:
    if not request.rights_confirmed:
        raise UserError("Confirm that you have permission to save this content.")
    fmt = next((f for f in info["formats"] if f["id"] == request.format_id and f["kind"] == request.mode), None)
    if not fmt:
        raise UserError("Choose a format from the inspected video.")
    video_outputs = {"mkv", "mp4", "webm", "mp4-h264"}
    audio_outputs = {"original", "mp3", "m4a", "opus", "flac", "wav"}
    if request.output not in (video_outputs if request.mode == "video" else audio_outputs):
        raise UserError("Choose an output format that matches video or audio mode.")
    if request.output == "mp4-h264" and fmt.get("dynamic_range") not in (None, "SDR"):
        raise UserError("HDR compatibility conversion needs tone mapping, which this release does not provide. Choose MKV to preserve HDR.")
    audio = None
    if request.mode == "video" and not fmt["has_audio"]:
        audio = next((f for f in info["formats"] if f["id"] == request.audio_id and f["kind"] == "audio"), None)
        if not audio:
            raise UserError("Choose an audio track for this video stream.")
    if request.output == "webm":
        if not str(fmt.get("vcodec", "")).startswith(("vp8", "vp9", "vp09", "av01")):
            raise UserError("WebM requires VP8, VP9, or AV1 video. Choose another stream or use MKV.")
        if not str((audio or fmt).get("acodec", "")).startswith(("opus", "vorbis")):
            raise UserError("WebM requires Opus or Vorbis audio. Choose another track or use MKV.")
    if request.subtitle and request.subtitle not in {s["id"] for s in info.get("subtitles", [])}:
        raise UserError("Choose a subtitle language returned by this inspection.")
    return fmt, audio


def download_command(request: DownloadRequest, info: dict, url: str, folder: Path, max_bytes: int) -> list[str]:
    fmt, audio = validate_selection(request, info)
    selection = fmt["id"] + ("+" + audio["id"] if audio else "")
    cmd = base_command() + ["--newline", "--no-simulate", "--progress", "--restrict-filenames",
                           "--concurrent-fragments", "4", "--max-filesize", str(max_bytes),
                           "--paths", str(folder), "--output", "%(title).120B [%(id)s].%(ext)s",
                           "--format", selection,
                           "--progress-template", "download:__DS_PROGRESS__%(progress)j",
                           "--print", "after_move:__DS_FILE__%(filepath)j",
                           "--print", "before_dl:__DS_STAGE__downloading",
                           "--print", "post_process:__DS_STAGE__processing"]
    if request.mode == "video":
        container = "mkv" if request.output == "mp4-h264" else request.output
        cmd += ["--merge-output-format", container, "--remux-video", container]
    elif request.output != "original":
        cmd += ["--extract-audio", "--audio-format", request.output, "--audio-quality", "0"]
    if request.metadata:
        cmd += ["--embed-metadata"]
    if request.thumbnail:
        cmd += ["--write-thumbnail"]
    if request.subtitle:
        source, lang = request.subtitle.split(":", 1)
        cmd += ["--write-subs" if source == "manual" else "--write-auto-subs", "--sub-langs", lang, "--convert-subs", "srt"]
    return [sys.executable, "-m", "downstream.worker", request.transfer] + cmd[3:] + ["--", url]


def run_process(cmd: list[str], cancel: threading.Event, register: Callable,
                line_handler: Callable[[str], None], timeout: int = 7200) -> None:
    if cancel.is_set():
        raise Cancelled()
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            bufsize=1, start_new_session=(os.name == "posix"))
    register(proc)
    timer = threading.Timer(timeout, lambda: stop_process(proc))
    timer.daemon = True
    timer.start()
    errors = []
    try:
        if cancel.is_set():
            stop_process(proc)
        assert proc.stdout is not None
        for line in proc.stdout:
            if cancel.is_set():
                stop_process(proc)
                raise Cancelled()
            errors.append(line.strip())
            errors = errors[-20:]
            line_handler(line.strip())
        proc.wait()
        if cancel.is_set():
            raise Cancelled()
        if proc.returncode:
            raise UserError(friendly_error("\n".join(errors)))
    finally:
        timer.cancel()
        if proc.poll() is None:
            stop_process(proc)
        if proc.stdout:
            proc.stdout.close()
        register(None)


def probe_media(path: Path) -> dict:
    try:
        proc = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
                              capture_output=True, text=True, timeout=30)
        if proc.returncode:
            raise ValueError()
        data = json.loads(proc.stdout)
        streams = data.get("streams", [])
        video = next((s for s in streams if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")), None)
        audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
        return {"video": video, "audio": audio, "duration": data.get("format", {}).get("duration")}
    except (ValueError, OSError, subprocess.TimeoutExpired):
        raise UserError("The resulting file could not be verified. It has not been marked complete.") from None


def verify_media(path: Path, fmt: dict, mode: str) -> dict:
    probe = probe_media(path)
    video = probe["video"]
    if not probe["audio"]:
        raise UserError("Verification found no audio stream in the finished file.")
    if mode == "video":
        if not video:
            raise UserError("Verification found no video stream in the finished file.")
        if fmt.get("height") and video.get("height") != fmt["height"]:
            raise UserError("The finished resolution does not match the selected format.")
        rate = video.get("avg_frame_rate") or video.get("r_frame_rate") or "0/1"
        num, den = rate.split("/")
        fps = float(num) / (float(den) or 1)
        if fmt.get("fps") and abs(fps - fmt["fps"]) > 1.1:
            raise UserError("The finished frame rate does not match the selected format.")
        return {"width": video.get("width"), "height": video.get("height"), "fps": round(fps, 3),
                "video_codec": video.get("codec_name"), "audio_codec": probe["audio"].get("codec_name"), "duration": probe["duration"]}
    return {"audio_codec": probe["audio"].get("codec_name"), "duration": probe["duration"]}

