import json
from pathlib import Path
import subprocess
import threading
import time

from fastapi.testclient import TestClient
import pytest

from downstream import engine, preview
from downstream.app import create_app
from downstream.models import LocalDownload


def fixture_source(media, info, folder):
    streams = []
    for stream in info["formats"]:
        target = folder / (stream["id"] + ".mp4")
        flags = ["-vn"] if stream["kind"] == "audio" else ([] if stream["has_audio"] else ["-an"])
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(media), *flags, "-c", "copy", str(target)], check=True)
        streams.append(dict(stream, format_id=stream["id"], protocol="https", url=target.as_uri(), ext="mp4"))
    return dict(id="local", title="Test", duration=1, extractor="generic", extractor_key="Generic", formats=streams)


@pytest.mark.parametrize("bounds,container", [
    ({}, "mkv"),
    ({"start_ms": 200, "end_ms": 700}, "mkv"),
    ({"start_ms": 200, "end_ms": 700}, "mp4"),
])
@pytest.mark.parametrize("muxed", [False, True])
def test_original_from_memory(media, info, tmp_path, bounds, container, muxed):
    if muxed:
        info["formats"][0].update(has_audio=True, acodec="aac")
    source = fixture_source(media, info, tmp_path)
    body = LocalDownload(inspection_id="i", rights_confirmed=True, output=container, **bounds)
    request = engine.original_selection(body, info)
    cmd = engine.download_command(request, info, "url", tmp_path, 10000000)
    assert cmd[cmd.index("--format")+1] == "v1+a1"
    cmd.insert(-2, "--enable-file-urls")
    lines = []
    engine.run_process(cmd, threading.Event(), lambda _: None, lines.append, timeout=15, source=source)
    output = Path(json.loads(next(x for x in lines if x.startswith("__DS_FILE__"))[11:]))
    assert output.suffix == "." + container
    streams = subprocess.check_output(["ffprobe","-v","error","-show_entries","stream=codec_type",
                                       "-of","csv=p=0",str(output)], text=True)
    assert sorted(streams.split()) == ["audio","video"]
    verified = engine.verify_media(output, info["formats"][0], "video")
    assert abs(float(verified["duration"]) - (.5 if bounds else 1)) < .12
    assert verified["audio_codec"] == "aac"


def test_local_save_collision_history_and_privacy(tmp_path, monkeypatch, info, media):
    monkeypatch.delenv("DOWNSTREAM_API_KEY", raising=False)
    downloads = tmp_path / "Downloads"
    downloads.mkdir()
    (downloads / "movie.mkv").write_bytes(b"existing")
    monkeypatch.setattr(engine, "inspect_video", lambda url: dict(info, _source={"private": "SECRET"}))

    def download(cmd, cancel, register, on_line, source=None):
        assert source["private"] == "SECRET"
        path = Path(cmd[cmd.index("--paths")+1]) / "movie.mkv"
        path.write_bytes(media.read_bytes())
        on_line("__DS_FILE__"+json.dumps(str(path)))

    monkeypatch.setattr(engine, "run_process", download)
    app = create_app(tmp_path/"data", downloads)
    with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 8888)) as client:
        client.get("/")
        inspection = client.post("/api/inspect", json={"url": "https://youtu.be/BaW_jenozKc"})
        assert "SECRET" not in inspection.text
        body = {"inspection_id":inspection.json()["inspection_id"], "rights_confirmed":True, "output":"mkv"}
        assert client.post("/api/downloads", json={**body, "folder": "/tmp"}).status_code == 422
        assert client.post("/api/downloads", json={**body, "output": "avi"}).status_code == 422
        response = client.post("/api/downloads", json=body)
        assert response.status_code == 202, response.text
        ident = response.json()["id"]
        manager = app.state.manager
        for _ in range(100):
            if ident not in manager.events:
                break
            time.sleep(.02)
        result = manager.get(ident)
        assert result["status"] == "completed", result
        assert "SECRET" not in json.dumps(result)
        assert result["saved_name"] == "movie (1).mkv"
        assert (downloads/"movie.mkv").read_bytes() == b"existing"
        manager.update(ident, created_epoch=time.time()-90000)
        manager.cleanup()
        assert manager.get(ident)["status"] == "completed"
        assert client.delete("/api/jobs/"+ident).status_code == 204
        assert (downloads/"movie (1).mkv").read_bytes() == media.read_bytes()


def test_preview_inputs():
    fmt = dict(vcodec="avc1", acodec="aac", height=360, protocol="https")
    valid = dict(fmt, url="https://r1.googlevideo.com/media")
    invalid = [dict(fmt, url=url) for url in ("file:///tmp/a", "https://googlevideo.com.example.org/file",
                                              "https://localhost/path")]
    assert preview.inputs({"formats":invalid + [valid]}) == [valid]


def test_preview_range(media, tmp_path):
    cmd = preview.command([{"url":str(media)}], 200, 700)
    i = cmd.index("-protocol_whitelist")
    del cmd[i:i+4]
    result = subprocess.run(cmd, check=True, capture_output=True)
    path = tmp_path/"preview.mp4"
    path.write_bytes(result.stdout)
    probe = engine.probe_media(path)
    assert probe["video"]["codec_name"] == "h264"
    assert probe["audio"]["codec_name"] == "aac"
    assert abs(float(probe["duration"])-.5) < .1


@pytest.mark.parametrize("container,codec", [("mkv", "opus"), ("mp4", "aac")])
def test_non_keyframe_clip_with_opus(tmp_path, info, container, codec):
    video, audio = info["formats"]
    info.update(duration=8)
    audio.update(ext="webm", acodec="opus")
    formats = []
    for item, name, args in [
        (video, "video.mp4", ["testsrc=size=320x180:rate=30", "-c:v", "libx264", "-g", "180"]),
        (audio, "audio.webm", ["sine=frequency=440:sample_rate=48000", "-c:a", "libopus"]),
    ]:
        file = tmp_path / name
        subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i",*args,"-t","8",str(file)],check=True)
        formats.append(dict(item, format_id=item["id"], protocol="https", url=file.as_uri()))
    source = dict(id="test", title="Test", duration=8, extractor="generic", extractor_key="Generic", formats=formats)
    body = LocalDownload(inspection_id="i", rights_confirmed=True, start_ms=4630, end_ms=6420, output=container)
    request = engine.original_selection(body, info)
    cmd = engine.download_command(request, info, "url", tmp_path, 10000000)
    cmd.insert(-2, "--enable-file-urls")
    lines = []
    engine.run_process(cmd, threading.Event(), lambda _: None, lines.append, timeout=15, source=source)
    output = Path(json.loads(next(x for x in lines if x.startswith("__DS_FILE__"))[11:]))
    verified = engine.verify_media(output, video, "video")
    assert output.suffix == "." + container
    assert verified["audio_codec"] == codec
    assert abs(float(verified["duration"]) - 1.79) < .12
    probe = engine.probe_media(output)
    assert abs(float(probe["video"]["start_time"]) - float(probe["audio"]["start_time"])) < .1


def test_original_prefers_resolution_fps_and_original_track():
    raw = {"formats": [
        {"format_id":"4k30", "height":2160, "fps":30, "vcodec":"vp9"},
        {"format_id":"4k60", "height":2160, "fps":60, "vcodec":"av01"},
        {"format_id":"hd", "height":1080, "fps":60, "vcodec":"avc1"},
        {"format_id":"low", "acodec":"aac", "format_note":"original"},
        {"format_id":"high", "acodec":"opus", "format_note":"English original"},
        {"format_id":"dub", "acodec":"opus", "format_note":"dubbed"},
    ]}
    result = engine.original_selection(LocalDownload(inspection_id="i"), engine.normalized_info(raw))
    assert (result.format_id, result.audio_id) == ("4k60", "high")


def test_rejected_clip_refresh_then_local_trim(tmp_path, monkeypatch, media, info):
    from downstream.models import MediaForbidden, UserError
    monkeypatch.delenv("DOWNSTREAM_API_KEY", raising=False)
    local = fixture_source(media, info, tmp_path)
    cached = dict(local, formats=[dict(f, url="https://r1.googlevideo.com/x?sig=STALE")
                                  for f in local["formats"]])
    monkeypatch.setattr(engine, "inspect_video", lambda url: dict(info, _source=cached))
    real_run = engine.run_process
    calls = []

    def force_rejection(cmd, cancel, register, on_line, source=None, **kwargs):
        if "--download-sections" in cmd:
            if source:
                assert source is cached
                calls.append("cached")
                raise UserError("FFmpeg failed with exit code 8.")
            assert cmd[-1] == "https://www.youtube.com/watch?v=BaW_jenozKc"
            calls.append("fresh")
            raise MediaForbidden("HTTP 403")
        if cmd[0] == "ffmpeg":
            calls.append("trim")
            assert Path(cmd[cmd.index("-i")+1]).is_file()
            return real_run(cmd, cancel, register, on_line)
        assert source is None
        assert cmd[3] == "standard"
        assert cmd[cmd.index("--format")+1] == "v1+a1"
        assert cmd[-1] == "https://www.youtube.com/watch?v=BaW_jenozKc"
        calls.append("native")
        cmd.insert(-2, "--enable-file-urls")
        return real_run(cmd, cancel, register, on_line, source=local)

    def reject_ranges(*args):
        calls.append("range")
        raise MediaForbidden("Media server returned HTTP 403.")

    monkeypatch.setattr(engine, "run_process", force_rejection)
    monkeypatch.setattr(engine, "local_clip", reject_ranges)
    app = create_app(tmp_path / "data", tmp_path / "saved")
    with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 8888)) as client:
        client.get("/")
        inspected = client.post("/api/inspect",json={"url":"https://youtu.be/BaW_jenozKc"}).json()
        job = client.post("/api/downloads",json={"inspection_id":inspected["inspection_id"],
                          "rights_confirmed":True,"start_ms":200,"end_ms":700}).json()
        ident = job["id"]
        manager = app.state.manager

        def done():
            for _ in range(250):
                if ident not in manager.events:
                    return manager.get(ident)
                time.sleep(.02)
            pytest.fail("Download did not finish")

        failed = done()
        assert failed["status"] == "failed" and "403" in failed["message"]
        assert calls == ["cached", "range", "fresh"]
        assert not manager.downloads.exists()
        response = client.post(f"/api/jobs/{ident}/retry?from_disk=true")
        assert response.status_code == 200, response.text
        result = done()
        assert result["status"] == "completed", result
        assert calls == ["cached", "range", "fresh", "native", "trim"]
        assert not (manager.root / ident).exists()
        assert len(list(manager.downloads.iterdir())) == 1
        saved = manager.downloads / result["saved_name"]
        assert saved.suffix == ".mp4" and result["verified"]["audio_codec"] == "aac"
        assert abs(float(engine.verify_media(saved,info["formats"][0],"video")["duration"]) - .5) < .12


def test_local_trim_cleans_source_on_failure(media, tmp_path, info, monkeypatch):
    from downstream.models import UserError
    def fail(cmd, cancel, register, on_line):
        if cmd[0] == "ffmpeg":
            raise UserError("Encoding error")
        target = Path(cmd[cmd.index("--paths")+1]) / "source.mkv"
        target.write_bytes(media.read_bytes())
        on_line("__DS_FILE__"+json.dumps(str(target)))
    monkeypatch.setattr(engine, "run_process", fail)
    request = engine.original_selection(LocalDownload(inspection_id="id", start_ms=200,
                                        end_ms=700, rights_confirmed=True),info)
    with pytest.raises(UserError,match="Encoding error"):
        engine.trim_from_disk(request, info, "url", tmp_path, 10000000, threading.Event(),
                              lambda _:None,lambda _:None)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("bounds", [{}, {"start_ms": 217, "end_ms": 717}])
def test_mp4_from_split_webm_tracks(tmp_path, info, monkeypatch, bounds):
    """Exercise the VP9 + Opus path with real local media at 60 fps."""
    from downstream.jobs import JobManager

    video, audio = info["formats"]
    video.update(vcodec="vp9", fps=60, ext="webm")
    audio.update(acodec="opus", ext="webm")
    tracks = []
    for item, source, flags in [
        (video, "testsrc2=size=320x180:rate=60", ["-c:v", "libvpx-vp9", "-deadline", "realtime"]),
        (audio, "sine=frequency=440:sample_rate=48000", ["-c:a", "libopus"]),
    ]:
        target = tmp_path / (item["id"] + ".webm")
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", source, "-t", "1",
                        *flags, str(target)], check=True)
        tracks.append(dict(item, format_id=item["id"], protocol="https", url=target.as_uri()))
    source = dict(id="test", title="Test", duration=1, extractor="generic", extractor_key="Generic", formats=tracks)
    process = engine.run_process

    def local_process(cmd, *args, **kwargs):
        if cmd[0] != "ffmpeg":
            cmd.insert(-2, "--enable-file-urls")
        return process(cmd, *args, **kwargs)

    monkeypatch.setattr(engine, "run_process", local_process)
    request = engine.original_selection(LocalDownload(inspection_id="i", rights_confirmed=True, **bounds), info)
    manager = JobManager(tmp_path / "work", downloads=tmp_path / "saved")
    try:
        job = manager.submit(request, info, "url", local=True, source=source)
        manager.pool.shutdown(wait=True)
        result = manager.get(job["id"])
        assert result["status"] == "completed", result["message"]
        path = manager.downloads / result["saved_name"]
        assert list(manager.downloads.iterdir()) == [path]
        assert not (manager.root / job["id"]).exists()
    finally:
        manager.close()
    assert path.suffix == ".mp4"
    data = path.read_bytes()
    assert b"ftyp" in data[:32] and 0 < data.index(b"moov") < data.index(b"mdat")
    verified = result["verified"]
    assert (verified["video_codec"], verified["audio_codec"]) == ("h264", "aac")
    assert (verified["width"], verified["height"], verified["fps"]) == (320, 180, 60)
    assert abs(float(verified["duration"]) - (.5 if bounds else 1)) < .08
    subprocess.run(["ffmpeg", "-v", "error", "-xerror", "-i", str(path), "-f", "null", "-"], check=True)


def test_mp4_encoding_copies_compatible_tracks_independently():
    source = {"video": {"codec_name": "h264", "pix_fmt": "yuv420p"}, "audio": {"codec_name": "opus"}}
    args = engine.mp4_encoding({}, source)
    assert "-c:v copy" in args and "-c:a aac" in args
    source = {"video": {"codec_name": "vp9"}, "audio": {"codec_name": "aac"}}
    args = engine.mp4_encoding({"dynamic_range": "HDR10"}, source)
    assert "-c:v libx265" in args and "-c:a copy" in args
    assert "-pix_fmt yuv420p10le" in args and "-tag:v hvc1" in args


def test_require_mp4_rejects_renamed_mkv(tmp_path, media):
    from downstream.models import UserError

    path = tmp_path / "fake.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(media), "-c", "copy",
                    "-f", "matroska", str(path)], check=True)
    with pytest.raises(UserError, match="MP4 format"):
        engine.verify_media(path, {}, "video", require_mp4=True)
