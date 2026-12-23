"""Exercise unlisted metadata without using a real creator's link or account."""
import json
import subprocess
import time

import pytest
from fastapi.testclient import TestClient

from downstream import check_video, engine, preview
from downstream.app import create_app
from downstream.models import canonical_url

VIDEO_ID = "UnList_9-Xa"
WATCH = f"https://www.youtube.com/watch?v={VIDEO_ID}"


@pytest.mark.parametrize("link", [
    WATCH + "&list=PL123&t=10",
    f"https://youtu.be/{VIDEO_ID}?si=share",
    f"https://studio.youtube.com/video/{VIDEO_ID}/edit",
    f"https://studio.youtube.com/video/{VIDEO_ID}/analytics/tab-overview/period-default",
    f"https://www.youtube-nocookie.com/embed/{VIDEO_ID}?start=3",
])
def test_creator_links(link):
    assert canonical_url(link) == WATCH


@pytest.mark.parametrize("link", [
    f"https://studio.youtube.com/channel/{VIDEO_ID}/videos",
    f"https://studio.youtube.com.invalid/video/{VIDEO_ID}/edit",
    "https://studio.youtube.com/video/invalid/edit",
    f"https://youtube-nocookie.com/watch?v={VIDEO_ID}",
])
def test_reject_other_creator_links(link):
    with pytest.raises(ValueError):
        canonical_url(link)


@pytest.fixture
def unlisted_video(tmp_path, monkeypatch, media):
    small = tmp_path / "small.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(media), "-vf", "scale=160:90",
                    "-c:v", "libx264", "-c:a", "copy", str(small)], check=True)
    monkeypatch.delenv("DOWNSTREAM_API_KEY", raising=False)
    raw = dict(id=VIDEO_ID, title="Unlisted video", duration=1, availability="unlisted",
               extractor="youtube", extractor_key="Youtube", formats=[
                   dict(format_id="18", url="https://r1.googlevideo.com/media?sig=SECRET",
                        protocol="https", ext="mp4", height=180, fps=30, vcodec="avc1", acodec="aac")
               ])
    raw["formats"].insert(0, dict(raw["formats"][0], format_id="low", height=90))
    run = subprocess.run
    def inspect(cmd, **kwargs):
        if "--dump-single-json" in cmd:
            assert cmd[-1] == WATCH
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(raw))
        return run(cmd, **kwargs)

    # Substitute a local media file only at the network boundary. Run the
    # application's normal FFmpeg preview, yt-dlp worker and verification.
    preview_command = preview.command
    def local_preview(streams, start, end):
        assert streams == [raw["formats"][1]]
        cmd = preview_command([{"url": str(media)}], start, end)
        i = cmd.index("-protocol_whitelist")
        del cmd[i:i+4]
        return cmd

    process = engine.run_process
    def local_process(cmd, *args, source=None, **kwargs):
        if cmd[0] == "ffmpeg":
            assert cmd[cmd.index("-c:v") + 1] == "copy"
            assert cmd[cmd.index("-c:a") + 1] == "copy"
            return process(cmd, *args, **kwargs)
        assert source["id"] == VIDEO_ID
        local = dict(source, formats=[dict(f, url=path.as_uri())
                                      for f, path in zip(source["formats"], [small, media])])
        cmd.insert(-2, "--enable-file-urls")
        return process(cmd, *args, source=local, **kwargs)

    monkeypatch.setattr(engine.subprocess, "run", inspect)
    monkeypatch.setattr(preview, "command", local_preview)
    monkeypatch.setattr(engine, "run_process", local_process)


@pytest.mark.parametrize("bounds", [{}, {"start_ms": 200, "end_ms": 700}])
@pytest.mark.parametrize("quality,height", [({}, 180), ({"format_id": "low"}, 90)])
def test_unlisted_preview_and_download(tmp_path, unlisted_video, bounds, quality, height):
    folder = tmp_path / "Downloads"
    app = create_app(tmp_path / "data", folder)
    with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 8888)) as client:
        client.get("/")
        result = client.post("/api/inspect", json={"url": f"https://studio.youtube.com/video/{VIDEO_ID}/edit"})
        assert result.status_code == 200, result.text
        assert "SECRET" not in result.text
        data = result.json()
        assert data["availability"] == "unlisted" and data["local_preview"]
        ident = data["inspection_id"]
        response = client.get(f"/api/preview/{ident}?start=200&end=700")
        assert response.status_code == 200 and b"ftyp" in response.content[:32]
        body = dict(inspection_id=ident, rights_confirmed=True, **bounds)
        assert client.post("/api/downloads", json=dict(body, format_id="missing")).status_code == 400
        job = client.post("/api/downloads", json=dict(body, **quality))
        assert job.status_code == 202, job.text
        for _ in range(200):
            state = client.get("/api/jobs/" + job.json()["id"]).json()
            if state["status"] in ("completed", "failed"):
                break
            time.sleep(.05)
        assert state["status"] == "completed", state
        assert abs(float(state["verified"]["duration"]) - (.5 if bounds else 1)) < .12
        assert state["verified"]["height"] == height
        assert state["verified"]["audio_codec"] == "aac"
        assert state["selection"]["output"] == "mp4"
        saved = folder / state["saved_name"]
        assert saved.suffix == ".mp4" and b"ftyp" in saved.read_bytes()[:32]
        assert list(folder.iterdir()) == [saved]


def test_live_check_with_local_fixtures(unlisted_video, capsys):
    check_video.check(WATCH)
    output = capsys.readouterr().out
    assert "Preview passed." in output
    assert "Original download passed. 320×180" in output
    assert "90p download passed. 160×90" in output
    assert "SECRET" not in output and VIDEO_ID not in output
