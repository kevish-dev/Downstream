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
import tempfile
from typing import Callable

from . import ranges
from .models import DownloadRequest, LocalDownload, MediaForbidden, UserError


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
    # Signed query strings contain long numeric tokens. Match actual HTTP
    # status messages only and never display server-supplied URLs or headers.
    low = re.sub(r"https?://\S+", "[source]", raw.lower())
    status = re.search(r"(?:http(?: error)?|server returned|http/\d(?:\.\d)?)[: ]+([45]\d\d)\b", low)
    if (status and status[1] == "429") or "too many requests" in low:
        return "YouTube is limiting requests. Wait before trying again."
    if "confirm you’re not a bot" in low or "confirm you're not a bot" in low:
        return "YouTube requested a sign-in or bot check. Downstream can download public and unlisted videos that play without signing in."
    if "private video" in low or "members-only" in low or "sign in" in low or "age" in low and "confirm" in low:
        return "This video requires account access. Private, age-restricted, and members-only videos are outside this release."
    if status:
        return f"The media server returned HTTP {status[1]}. Inspect the link again."
    if "forbidden" in low:
        return "YouTube rejected this stream. Try inspecting the link again; the extractor may also need an update."
    if "requested format" in low or "format is not available" in low:
        return "That exact format is no longer available. Inspect the link again to refresh the choices."
    for token, reason in (
        ("not on whitelist", "FFmpeg blocked a required media protocol."),
        ("protocol not found", "FFmpeg lacks a required media protocol."),
        ("invalid data found", "FFmpeg received invalid media data."),
        ("unknown encoder", "FFmpeg is missing the requested encoder."),
        ("unrecognized option", "FFmpeg did not recognize a command option."),
        ("option not found", "FFmpeg rejected a media option."),
        ("error opening input", "FFmpeg could not open the media input."),
        ("connection reset", "The media connection was reset."),
        ("certificate verify failed", "The TLS certificate could not be verified."),
        ("moov atom not found", "The MP4 stream is missing its index."),
        ("error opening output", "FFmpeg could not open its output file."),
        ("error while opening encoder", "FFmpeg could not start the video encoder."),
    ):
        if token in low:
            return reason
    failure = re.search(r"ffmpeg exited with code (-?\d+)", low)
    if failure:
        return f"FFmpeg failed with exit code {failure[1]}."
    if "unsupported" in low or "not currently supported in container" in low:
        return "The selected codecs cannot use this container. Choose MKV or the MP4 compatibility conversion."
    if "no space" in low or "disk quota" in low:
        return "There is not enough free disk space. Clear completed downloads and try again."
    if "failed to resolve" in low or "name resolution" in low:
        return "Could not resolve YouTube’s address. Check your internet connection and DNS settings."
    if "timeout" in low or "timed out" in low or "unable to download" in low:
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
    # Prefer resolution and frame rate. Stable sorting preserves yt-dlp's
    # ranking of codecs for equal dimensions and rates.
    videos = sorted((f for f in formats if f["kind"] == "video"),
                    key=lambda f: ((f["height"] or 0) * (f["width"] or f["height"] or 0), f["fps"] or 0))
    audios = [f for f in formats if f["kind"] == "audio"]
    originals = [f for f in audios if re.search(r"\boriginal\b", f["note"] or "", re.I)]
    if originals:
        audios = originals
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
        raw = json.loads(result.stdout)
        info = normalized_info(raw)
    except (ValueError, TypeError):
        raise UserError("The engine returned unreadable video information.") from None
    if info["live"]:
        raise UserError("Live broadcasts are outside this release. Try the video once the broadcast has finished processing.")
    if not info["formats"]:
        raise UserError("YouTube returned no downloadable streams. Check that the link plays while signed out.")
    # Hold the signed source only in the short-lived inspection cache.
    # Drop descriptions of unrelated material and large subtitle dictionaries.
    info["_source"] = {key: raw[key] for key in (
        "id", "title", "formats", "duration", "webpage_url", "extractor", "extractor_key",
        "http_headers", "uploader", "channel", "upload_date", "description",
    ) if key in raw}
    return info


def original_selection(body: LocalDownload, info: dict) -> DownloadRequest:
    # The extractor orders streams by quality, including original-language preference.
    selected_id = body.format_id or info["best_video_id"]
    video = next((f for f in info["formats"] if f["kind"] == "video" and f["id"] == selected_id), None)
    if body.format_id and not video:
        raise UserError("The selected quality is unavailable. Inspect the link again.")
    audio_id = info["best_audio_id"]
    if not video or (not video["has_audio"] and not audio_id):
        raise UserError("No video with audio is available for this link.")
    return DownloadRequest(**body.model_dump(exclude={"format_id", "output"}), format_id=video["id"], audio_id=audio_id,
                           output="original" if body.output == "mkv" else "mp4", metadata=False)


def validate_selection(request: DownloadRequest, info: dict) -> tuple[dict, dict | None]:
    if not request.rights_confirmed:
        raise UserError("Confirm that you have permission to save this content.")
    fmt = next((f for f in info["formats"] if f["id"] == request.format_id and f["kind"] == request.mode), None)
    if not fmt:
        raise UserError("Choose a format from the inspected video.")
    video_outputs = {"original", "mkv", "mp4", "webm", "mp4-h264"}
    audio_outputs = {"original", "mp3", "m4a", "opus", "flac", "wav"}
    if request.output not in (video_outputs if request.mode == "video" else audio_outputs):
        raise UserError("Choose an output format that matches video or audio mode.")
    if request.output == "mp4-h264" and fmt.get("dynamic_range") not in (None, "SDR"):
        raise UserError("HDR compatibility conversion needs tone mapping, which this release does not provide. Choose MKV to preserve HDR.")
    if request.start_ms is not None or request.end_ms is not None:
        duration = info.get("duration")
        if not duration or request.start_ms is None or request.end_ms is None:
            raise UserError("Trimming requires a known duration and both time points.")
        if not request.start_ms < request.end_ms <= round(duration * 1000):
            raise UserError("Select a start before the end, within the video.")
        if request.end_ms - request.start_ms < 100:
            raise UserError("Select at least 0.1 seconds.")
        if (request.output not in {"mp4", "mp4-h264", "mp3"} and
                not (request.mode == "video" and request.output == "original")) or request.subtitle or request.thumbnail:
            raise UserError("Choose Original video, MP4 or MP3 without additional files for a clip.")
    audio = None
    if request.mode == "video" and (not fmt["has_audio"] or (request.output in {"original", "mp4"} and request.audio_id)):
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


def clip_command(request: DownloadRequest, info: dict, url: str, folder: Path, max_bytes: int) -> list[str]:
    """Let yt-dlp resolve fresh URLs and seek each FFmpeg input before decoding."""
    fmt, audio = validate_selection(request, info)
    start, end = request.start_ms, request.end_ms
    selection = fmt["id"] + ("+" + audio["id"] if audio else "")
    name = f"%(title).100B [%(id)s] {start}-{end}ms.%(ext)s"
    cmd = base_command() + [
        "--no-simulate", "--no-continue", "--force-overwrites", "--restrict-filenames",
        "--paths", str(folder), "--output", name, "--format", selection,
        "--download-sections", f"*{start / 1000:.3f}-{end / 1000:.3f}",
        "--force-keyframes-at-cuts", "--print", "after_move:__DS_FILE__%(filepath)j",
    ]
    if request.mode == "video":
        if fmt["has_audio"] and audio:
            cmd += ["--audio-multistreams"]
        container = "mkv" if request.output == "original" else "mp4"
        cmd += ["--merge-output-format", container]
    else:
        container = "mp3"
    cmd += ["--remux-video", container]
    return cmd + ["--downloader-args", "ffmpeg_o:" + clip_encoding(request, fmt, max_bytes), "--", url]


def mp4_video_format(fmt):
    if fmt.get("dynamic_range") in (None, "SDR"):
        return "h264", "yuv420p"
    return "hevc", "yuv420p10le"


def video_encoding(fmt):
    if fmt.get("dynamic_range") in (None, "SDR"):
        return "-c:v libx264 -preset veryfast -crf 15 -pix_fmt yuv420p"
    return "-c:v libx265 -preset fast -crf 16 -pix_fmt yuv420p10le"


def mp4_encoding(fmt, source=None):
    """Copy compatible tracks on full downloads. Clips need precise cuts on both tracks."""
    video = (source or {}).get("video") or {}
    audio = (source or {}).get("audio") or {}
    codec, pixels = mp4_video_format(fmt)
    copy_video = video.get("codec_name") == codec and video.get("pix_fmt") == pixels
    args = "-c:v copy" if copy_video else video_encoding(fmt)
    if codec == "hevc":
        args += " -tag:v hvc1"
    args += " -c:a copy" if audio.get("codec_name") == "aac" else " -c:a aac -b:a 256k"
    return args + " -movflags +faststart -f mp4"


def clip_encoding(request, fmt, max_bytes):
    start, end = request.start_ms, request.end_ms
    # Force a consistent container even for a muxed WebM input. The remux
    # postprocessor normalizes the extension if it differs from the source.
    args = f"-t {(end - start) / 1000:.3f} -fs {max_bytes} -progress pipe:1 -nostats"
    if request.output == "original":
        # Decode only the requested section for frame-accurate cuts. Keep the
        # original audio packets and preserve HDR transfer and color metadata.
        # An explicit output seek discards negative-timestamp audio packets
        # retained by FFmpeg when the input seek lands on an earlier keyframe.
        args += " -ss 0 -c:a copy -f matroska " + video_encoding(fmt)
    elif request.output == "mp4":
        args += " -ss 0 " + mp4_encoding(fmt)
    elif request.mode == "video":
        args += " -c:v libx264 -preset veryfast -crf 18 -pix_fmt yuv420p -c:a aac -b:a 192k -movflags +faststart -f mp4"
    else:
        args += " -vn -c:a libmp3lame -q:a 2 -f mp3"
    return args


def clip_tracks(request, info, source):
    """Match direct tracks without changing resolution, frame rate or dynamic range."""
    video, audio = validate_selection(request, info)
    direct = {str(f.get("format_id")): f for f in source["formats"] if ranges.direct(f)}
    selected = []
    for fmt in [video, audio]:
        if not fmt:
            continue
        track = direct.get(fmt["id"])
        if track is None:
            keys = ("width", "height", "fps", "dynamic_range") if fmt["kind"] == "video" else ("language", "acodec")
            track = next((direct[f["id"]] for f in info["formats"]
                          if f["id"] in direct and f["kind"] == fmt["kind"]
                          and all(f.get(k) == fmt.get(k) for k in keys)
                          and (audio or f["has_audio"])), None)
        if not track:
            return []
        selected.append(track)
    return selected


def clip_path(request, info, folder):
    name = re.sub(r"[^\w .-]", "_", info["title"])[:55].strip(" .") or "Video"
    extension = "mkv" if request.output == "original" else "mp4"
    return folder / f"{name} {request.start_ms}-{request.end_ms}ms.{extension}"


def trim_from_disk(request, info, url, folder, max_bytes, cancel, register, on_line):
    """Use a fresh native transfer and let FFmpeg seek only on a local file."""
    fmt, audio = validate_selection(request, info)
    sizes = [f.get("size") or 0 for f in (fmt, audio) if f]
    if max(sizes) > max_bytes or shutil.disk_usage(folder).free < sum(sizes) * 2 + 512 * 1024**2:
        raise UserError("The full tracks exceed the transfer limit or available temporary disk space.")
    full = request.model_copy(update={"start_ms": None, "end_ms": None, "transfer": "standard", "output": "original"})
    original = None

    def capture(line):
        nonlocal original
        if line.startswith("__DS_FILE__"):
            original = Path(json.loads(line.removeprefix("__DS_FILE__"))).resolve()
        else:
            on_line(line)

    with tempfile.TemporaryDirectory(prefix="source-", dir=folder) as temp:
        work = Path(temp).resolve()
        command = download_command(full, info, url, work, max_bytes)
        # No cached inspection JSON and no remote FFmpeg seek. Resolve the
        # precise selected IDs through yt-dlp in the same process that fetches them.
        run_process(command, cancel, register, capture)
        if cancel.is_set():
            raise Cancelled()
        if not original or not original.is_relative_to(work) or not original.is_file():
            raise UserError("The full source could not be downloaded for local trimming.")
        verified = verify_media(original, fmt, "video")
        duration = float(verified.get("duration") or 0)
        if duration and request.end_ms > duration * 1000 + 1000:
            raise UserError("The downloaded source ends before the selected clip.")
        on_line("__DS_STAGE__processing")
        output = clip_path(request, info, folder)
        cmd = ["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-ss",
               str(request.start_ms / 1000), "-i", str(original), "-map", "0:v:0", "-map", "0:a:0"]
        cmd += clip_encoding(request, fmt, max_bytes).split() + [str(output)]
        run_process(cmd, cancel, register, on_line)
        return output, duration


def local_clip(request, info, source, folder, max_bytes, cancel, register, on_line):
    tracks = clip_tracks(request, info, source)
    fmt, _ = validate_selection(request, info)
    output = clip_path(request, info, folder)
    with ranges.local_tracks(tracks) as local:
        cmd = ["ffmpeg", "-nostdin", "-y", "-loglevel", "error"]
        for track in local:
            cmd += ["-protocol_whitelist", "http,tcp", "-rw_timeout", "20000000",
                    "-ss", str(request.start_ms / 1000), "-i", track["url"]]
        cmd += ["-map", "0:v:0", "-map", f"{len(local)-1}:a:0"]
        cmd += clip_encoding(request, fmt, max_bytes).split() + [str(output)]
        run_process(cmd, cancel, register, on_line)
    return output


def download_command(request: DownloadRequest, info: dict, url: str, folder: Path, max_bytes: int) -> list[str]:
    if request.start_ms is not None:
        return clip_command(request, info, url, folder, max_bytes)
    fmt, audio = validate_selection(request, info)
    selection = fmt["id"] + ("+" + audio["id"] if audio else "")
    cmd = base_command() + ["--newline", "--no-simulate", "--progress", "--restrict-filenames",
                           "--concurrent-fragments", "8" if request.transfer == "auto" else "4", "--max-filesize", str(max_bytes),
                           "--paths", str(folder), "--output", "%(title).120B [%(id)s].%(ext)s",
                           "--format", selection,
                           "--progress-template", "download:__DS_PROGRESS__%(progress)j",
                           "--print", "after_move:__DS_FILE__%(filepath)j",
                           "--print", "before_dl:__DS_STAGE__downloading",
                           "--print", "post_process:__DS_STAGE__processing"]
    if request.mode == "video":
        container = "mkv" if request.output in {"mp4-h264", "original"} else request.output
        cmd += ["--merge-output-format", container, "--remux-video", container]
        if fmt["has_audio"] and audio:
            # Keep the selected standalone track instead of the lower-quality
            # audio bundled with a progressive video.
            cmd += ["--audio-multistreams", "--postprocessor-args", "Merger+ffmpeg_o:-map -0:a"]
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
                line_handler: Callable[[str], None], timeout: int = 7200, source: dict | None = None) -> None:
    if cancel.is_set():
        raise Cancelled()
    if source:
        cmd = cmd[:-2] + ["--load-info-json", "-"]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE if source else None, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            bufsize=1, start_new_session=(os.name == "posix"))
    register(proc)
    timer = threading.Timer(timeout, lambda: stop_process(proc))
    timer.daemon = True
    timer.start()
    errors = []
    try:
        if cancel.is_set():
            stop_process(proc)
        if source:
            try:
                with proc.stdin:
                    proc.stdin.write(json.dumps(source))
            except BrokenPipeError:
                pass  # Collect the process error below.
        assert proc.stdout is not None
        for line in proc.stdout:
            if cancel.is_set():
                stop_process(proc)
                raise Cancelled()
            if not line.startswith("__DS_") and len(errors) < 80:
                errors.append(line.strip()[:4096])
            line_handler(line.strip())
        proc.wait()
        if cancel.is_set():
            raise Cancelled()
        if proc.returncode:
            reason = friendly_error("\n".join(errors))
            if "HTTP 403" in reason:
                raise MediaForbidden(reason)
            raise UserError(reason)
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
        container = data.get("format", {})
        return {"video": video, "audio": audio, "duration": container.get("duration"),
                "formats": container.get("format_name", "").split(",")}
    except (ValueError, OSError, subprocess.TimeoutExpired):
        raise UserError("The resulting file could not be verified. It has not been marked complete.") from None


def verify_media(path: Path, fmt: dict, mode: str, *, require_mp4: bool = False) -> dict:
    probe = probe_media(path)
    video = probe["video"]
    if not probe["audio"]:
        raise UserError("Verification found no audio stream in the finished file.")
    if mode == "video":
        if not video:
            raise UserError("Verification found no video stream in the finished file.")
        if require_mp4:
            codec, pixels = mp4_video_format(fmt)
            if (path.suffix.lower() != ".mp4" or "mp4" not in probe["formats"]
                    or video.get("codec_name") != codec or video.get("pix_fmt") != pixels
                    or probe["audio"].get("codec_name") != "aac"):
                raise UserError("The finished file does not match the requested MP4 format.")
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

