import asyncio
from contextlib import contextmanager
import io
import socket
import subprocess
import sys
import threading
from types import SimpleNamespace

import pytest

from downstream import engine, preview, ranges
from downstream.models import LocalDownload, UserError
from downstream.jobs import JobManager

TRACK = dict(format_id="v1", url="https://r1.googlevideo.com/video?sig=SECRET",
             protocol="https", vcodec="h264", acodec="aac", height=180, fps=30)


def test_range_handler_seeks_in_bounded_blocks(monkeypatch):
    content = b"0123456789"
    reads = []

    def upstream(track, start, stop):
        reads.append((start,stop))
        return content[start:stop+1], len(content)

    monkeypatch.setattr(ranges, "CHUNK", 3)
    monkeypatch.setattr(ranges, "read_range", upstream)
    server = SimpleNamespace(routes={"/test":TRACK}, closing=threading.Event())
    client, peer = socket.socketpair()
    with client, peer:
        client.sendall(b"GET /test HTTP/1.0\r\nRange: bytes=2-8\r\n\r\n")
        ranges.RangeHandler(peer, ("127.0.0.1", 1234), server)
        peer.shutdown(socket.SHUT_WR)
        with client.makefile("rb") as response:
            headers, data = response.read().split(b"\r\n\r\n")
    assert b"206 Partial Content" in headers
    assert b"Content-Range: bytes 2-8/10" in headers
    assert data == content[2:9]
    assert reads == [(2,4), (5,7), (8,8)]


def test_range_validation(monkeypatch):
    def upstream(request, timeout):
        assert request.get_header("Range") == "bytes=1-3"
        response = io.BytesIO(b"abc")
        response.status = 206
        response.headers = {"Content-Range":"bytes 2-4/12"}
        return response

    monkeypatch.setattr(ranges, "build_opener", lambda *_: SimpleNamespace(open=upstream))
    with pytest.raises(UserError, match="unexpected byte range"):
        ranges.read_range(TRACK,1,3)


def test_ffmpeg_preview_reports_error_without_link():
    async def read():
        cmd = [sys.executable, "-c", "import sys; print('HTTP error 403 Forbidden https://example.org/?sig=SECRET',file=sys.stderr);sys.exit(8)"]
        return [part async for part in preview.stream(cmd,asyncio.Semaphore(1))]
    with pytest.raises(UserError, match="HTTP 403") as error:
        asyncio.run(read())
    assert "SECRET" not in str(error.value)


def test_preview_retries_before_first_frame(monkeypatch, tmp_path, media):
    @contextmanager
    def local(tracks):
        assert tracks == [TRACK]
        yield [{"url":str(media)}]

    def command(tracks, start, end):
        if tracks[0] == TRACK:
            return [sys.executable, "-c", "print('ftyp moov');raise SystemExit(1)"]
        cmd = original(tracks, start, end)
        i = cmd.index("-protocol_whitelist")
        del cmd[i:i+4]
        return cmd

    original = preview.command
    monkeypatch.setattr(preview,"command",command)
    monkeypatch.setattr(ranges,"local_tracks",local)
    async def read():
        return b"".join([part async for part in preview.play({"formats":[TRACK]},200,700,asyncio.Semaphore(1))])
    path = tmp_path/"preview.mp4"
    path.write_bytes(asyncio.run(read()))
    result = engine.verify_media(path, {"height":180}, "video")
    assert abs(float(result["duration"])-.5) < .1
    subprocess.run(["ffmpeg","-v","error","-xerror","-i",str(path),"-f","null","-"],check=True)


def test_clip_recovery_uses_local_decoder(monkeypatch, tmp_path, media, info):
    @contextmanager
    def local(tracks):
        assert tracks == [TRACK]
        yield [{"url":str(media)}]

    def local_run(cmd, *args, **kwargs):
        if "--download-sections" in cmd:
            raise UserError("Direct download unavailable.")
        index = cmd.index("-protocol_whitelist")
        del cmd[index:index+4]
        return original(cmd,*args,**kwargs)

    original = engine.run_process
    monkeypatch.setattr(ranges, "local_tracks", local)
    monkeypatch.setattr(engine, "run_process", local_run)
    info["formats"][0].update(has_audio=True, acodec="aac")
    info["best_audio_id"] = None
    request = engine.original_selection(LocalDownload(inspection_id="i", start_ms=200, end_ms=700,
                                                       rights_confirmed=True), info)
    manager = JobManager(tmp_path / "work", downloads=tmp_path / "saved")
    try:
        job = manager.submit(request, info, "url", local=True, source={"formats":[TRACK]})
        manager.pool.shutdown(wait=True)
        result = manager.get(job["id"])
        assert result["status"] == "completed", result
        path = manager.downloads / result["saved_name"]
    finally:
        manager.close()
    assert path.suffix == ".mp4"
    result = engine.verify_media(path, TRACK, "video", require_mp4=True)
    assert abs(float(result["duration"])-.5) < .1
    subprocess.run(["ffmpeg","-v","error","-xerror","-i",str(path),"-f","null","-"],check=True)


def test_clip_recovery_never_reduces_resolution(info):
    request = engine.original_selection(LocalDownload(inspection_id="i", rights_confirmed=True), info)
    info["formats"].append(dict(info["formats"][0],id="low",height=90,width=160))
    assert engine.clip_tracks(request,info,{"formats":[dict(TRACK,format_id="low")]}) == []


def mock_media_responses(monkeypatch, responses):
    """Run the real urllib redirect and header processing without opening a socket."""
    from email.message import Message
    from urllib.response import addinfourl

    requests = []

    def https_open(handler, req):
        requests.append(req)
        status, fields, body = responses[len(requests)-1]
        headers = Message()
        for key, value in fields.items():
            headers[key] = value
        response = addinfourl(io.BytesIO(body), headers, req.full_url, status)
        response.msg = "Test response"
        return response

    monkeypatch.setattr(ranges.HTTPSHandler, "https_open", https_open)
    return requests


def test_cdn_handoff_preserves_nonzero_range_and_signature(monkeypatch):
    target = "https://rr2---sn-test.googlevideo.com/videoplayback?sig=NEW%2BKEY&n=a%2Fb"
    requests = mock_media_responses(monkeypatch, [
        (302, {"Location":target}, b""),
        (307, {"Location":"/next?sig=SECOND%3D"}, b""),
        (206, {"Content-Range":"bytes 5242880-5242883/100000000"}, b"abcd"),
    ])
    track = dict(TRACK, http_headers={"User-Agent":"Test Agent", "Cookie":"SECRET", "Authorization":"SECRET"})
    assert ranges.read_range(track, 5242880, 5242883) == (b"abcd", 100000000)
    assert requests[1].full_url == target
    assert requests[2].full_url == "https://rr2---sn-test.googlevideo.com/next?sig=SECOND%3D"
    for req in requests:
        assert req.get_header("Range") == "bytes=5242880-5242883"
        assert req.get_header("Accept-encoding") == "identity"
        assert req.get_header("User-agent") == "Test Agent"
        assert not req.has_header("Cookie") and not req.has_header("Authorization")


@pytest.mark.parametrize("target", [
    "http://r2.googlevideo.com/media",
    "https://127.0.0.1/media",
    "https://r2.googlevideo.com.example.org/media",
    "https://user@r2.googlevideo.com/media",
    "https://r2.googlevideo.com:8765/media",
])
def test_untrusted_media_redirect_stops_before_request(monkeypatch, target):
    requests = mock_media_responses(monkeypatch, [
        (302, {"Location":"https://r2.googlevideo.com/ok"}, b""),
        (302, {"Location":target+"?sig=SECRET"}, b""),
    ])
    with pytest.raises(UserError, match="outside") as error:
        ranges.read_range(TRACK, 0, 10)
    assert len(requests) == 2
    assert "SECRET" not in str(error.value)


def test_media_redirect_loop(monkeypatch):
    requests = mock_media_responses(monkeypatch, [(302, {"Location":TRACK["url"]}, b"")])
    with pytest.raises(UserError, match="loop"):
        ranges.read_range(TRACK, 0, 10)
    assert len(requests) == 1


@pytest.mark.parametrize("container,audio_codec", [("mp4", "aac"), ("mkv", "copy")])
def test_redirected_4k60_clip_preserves_selection_and_timestamps(monkeypatch, tmp_path, container, audio_codec):
    """Exercise both signed tracks for the failed 57.158–127.000 selection."""
    video = dict(TRACK, format_id="315", height=2160, width=3840, fps=60,
                 acodec="none", vcodec="vp9", ext="webm", dynamic_range="SDR")
    audio = dict(TRACK, format_id="251", vcodec="none", acodec="opus", ext="webm",
                 url="https://r1.googlevideo.com/audio?sig=SECRET")
    source = dict(formats=[video, audio], title="Test video", duration=127)
    info = engine.normalized_info(source)
    request = engine.original_selection(LocalDownload(inspection_id="i", start_ms=57158,
                                        end_ms=127000, rights_confirmed=True, output=container), info)
    calls = mock_media_responses(monkeypatch, [
        (302, {"Location":"https://rr2.googlevideo.com/video?sig=NEW"}, b""),
        (206, {"Content-Range":"bytes 9000-9003/10000"}, b"data"),
        (302, {"Location":"https://rr3.googlevideo.com/audio?sig=NEW"}, b""),
        (206, {"Content-Range":"bytes 1000-1003/2000"}, b"data"),
    ])

    @contextmanager
    def redirected(tracks):
        assert [f["format_id"] for f in tracks] == ["315", "251"]
        for track, pos in zip(tracks, (9000, 1000)):
            assert ranges.read_range(track, pos, pos+3)[0] == b"data"
        yield [{"url":"http://127.0.0.1/video"}, {"url":"http://127.0.0.1/audio"}]

    def inspect_command(cmd, *args):
        assert [cmd[i+1] for i, arg in enumerate(cmd) if arg == "-ss"] == ["57.158","57.158","0"]
        assert cmd[cmd.index("-t")+1] == "69.842"
        assert cmd[cmd.index("-c:a")+1] == audio_codec
        assert "-vf" not in cmd and "-r" not in cmd
        assert cmd[-1].endswith("." + container)

    monkeypatch.setattr(ranges,"local_tracks",redirected)
    monkeypatch.setattr(engine,"run_process",inspect_command)
    engine.local_clip(request,info,source,tmp_path,10000000,threading.Event(),lambda _: None,lambda _: None)
    assert len(calls) == 4
