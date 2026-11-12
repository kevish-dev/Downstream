from __future__ import annotations

import re
from urllib.parse import parse_qs, urlparse

from pydantic import BaseModel, ConfigDict, Field
from typing import Literal


def canonical_url(value: str) -> str:
    """Accept only a single YouTube video, never arbitrary extractor URLs."""
    if len(value) > 2048:
        raise ValueError("The video link is too long.")
    if not value.startswith(("https://", "http://")):
        value = "https://" + value
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https") or parsed.username or parsed.password:
        raise ValueError("Paste a public YouTube video link.")
    try:
        if parsed.port is not None:
            raise ValueError("Custom ports are not supported.")
    except ValueError:
        raise ValueError("Custom ports are not supported.") from None
    host = (parsed.hostname or "").lower()
    parts = parsed.path.strip("/").split("/")
    if host in ("youtu.be", "www.youtu.be"):
        video_id = parts[0] if len(parts) == 1 else ""
    elif host in ("youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"):
        if parsed.path == "/watch":
            video_id = parse_qs(parsed.query).get("v", [""])[0]
        elif len(parts) == 2 and parts[0] in ("shorts", "live", "embed"):
            video_id = parts[1]
        else:
            video_id = ""
    else:
        video_id = ""
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
        raise ValueError("Paste a YouTube video link, not a channel or playlist link.")
    return f"https://www.youtube.com/watch?v={video_id}"


class InspectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str = Field(min_length=1, max_length=2048)


class DownloadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    inspection_id: str
    mode: Literal["video", "audio"] = "video"
    transfer: Literal["auto", "standard"] = "auto"
    format_id: str
    audio_id: str | None = None
    output: Literal["mkv", "mp4", "webm", "mp4-h264", "original", "mp3", "m4a", "opus", "flac", "wav"] = "mkv"
    metadata: bool = True
    thumbnail: bool = False
    subtitle: str | None = Field(default=None, max_length=40)
    rights_confirmed: bool = False


class UserError(Exception):
    pass

