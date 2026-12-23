import json
import subprocess
import pytest
from pydantic import ValidationError

from downstream import engine
from downstream.models import DownloadRequest, UserError


def clip(**overrides):
    return DownloadRequest(**dict(dict(inspection_id="test", format_id="v1", audio_id="a1",
                                       output="mp4-h264", rights_confirmed=True, start_ms=200, end_ms=700),
                                  **overrides))


@pytest.mark.parametrize("bounds", [
    {"start_ms": None}, {"end_ms": None}, {"start_ms": -1}, {"end_ms": 1001},
    {"end_ms": 200}, {"start_ms": 800}, {"start_ms": 699}, {"end_ms": 800.5},
    {"start_ms": False}, {"output": "mkv"}, {"subtitle": "manual:en"},
])
def test_invalid_clip(info, bounds):
    with pytest.raises((ValidationError, UserError)):
        engine.validate_selection(clip(**bounds), info)


@pytest.mark.parametrize("kind", ["split", "muxed", "audio"])
def test_real_section_export(tmp_path, info, media, kind):
    # Feed the actual downloader local test media without a web server or YouTube.
    video, audio = info["formats"]
    if kind == "muxed":
        video.update(has_audio=True, acodec="aac")
    request = clip(mode="audio", format_id="a1", output="mp3") if kind == "audio" else clip()
    formats = []
    for stream in [video, audio]:
        file = tmp_path / (stream["id"] + ".mp4")
        flags = [] if stream["has_audio"] and stream["kind"] == "video" else (
            ["-vn"] if stream["kind"] == "audio" else ["-an"])
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(media), *flags, "-c", "copy", str(file)], check=True)
        formats.append(dict(stream, format_id=stream["id"], url=file.as_uri(), protocol="https", ext="mp4"))
    fixture = tmp_path / "source.json"
    fixture.write_text(json.dumps(dict(id="test", title="Clip", extractor="generic", extractor_key="Generic",
                                       duration=1, formats=formats, webpage_url="https://example.org/")))
    cmd = engine.download_command(request, info, "url", tmp_path, 10000000)
    assert cmd[cmd.index("--download-sections") + 1] == "*0.200-0.700"
    cmd[-2:] = ["--enable-file-urls", "--load-info-json", str(fixture), "--verbose"]
    result = subprocess.run(cmd, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr[-2000:]
    assert "out_time_us=" in result.stdout, result.stdout
    output = json.loads(result.stdout.split("__DS_FILE__")[-1])
    verified = engine.verify_media(file.parent / output, audio if kind == "audio" else video, request.mode)
    assert abs(float(verified["duration"]) - .5) < .1
    if kind == "audio":
        assert verified["audio_codec"] == "mp3"
    else:
        assert verified["video_codec"] == "h264"
        assert verified["audio_codec"] == "aac"
