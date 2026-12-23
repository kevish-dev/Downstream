import json
from pathlib import Path
import sys
import time

from fastapi.testclient import TestClient
import pytest
from downstream import engine
from downstream.app import create_app
from downstream.jobs import JobManager
from downstream.models import DownloadRequest


@pytest.fixture
def client(tmp_path,monkeypatch):
    monkeypatch.delenv("DOWNSTREAM_API_KEY",raising=False)
    with TestClient(create_app(tmp_path/"data"),base_url="http://localhost") as client:
        client.get("/")
        yield client


def fake_download(monkeypatch,media):
    def command(request,info,url,folder,max_bytes):
        target=folder/"fixture.mp4"
        script="import shutil,json;shutil.copyfile("+repr(str(media))+","+repr(str(target))+");print('__DS_PROGRESS__'+json.dumps({'downloaded_bytes':1000,'total_bytes':1000}));print('__DS_FILE__'+json.dumps("+repr(str(target))+"))"
        return [sys.executable,"-c",script]
    monkeypatch.setattr(engine,"download_command",command)


def create_job(client,monkeypatch,info):
    monkeypatch.setattr(engine,"inspect_video",lambda url:info)
    inspected=client.post("/api/inspect",json={"url":"https://youtu.be/BaW_jenozKc"})
    assert inspected.status_code == 200, inspected.text
    body={"inspection_id":inspected.json()["inspection_id"],"format_id":"v1","audio_id":"a1","output":"mkv","rights_confirmed":True}
    response=client.post("/api/jobs",json=body)
    assert response.status_code == 202,response.text
    return response.json()["id"]


def wait_job(client,ident):
    for _ in range(100):
        job=client.get(f"/api/jobs/{ident}").json()
        if job["status"] in {"completed","failed","cancelled"}:
            return job
        time.sleep(.03)
    pytest.fail("job did not finish")


def test_authentication_required(tmp_path,monkeypatch):
    monkeypatch.setenv("DOWNSTREAM_API_KEY","test-secret")
    with TestClient(create_app(tmp_path),base_url="http://localhost") as client:
        client.get("/")
        assert client.get("/api/jobs").status_code==401
        assert client.post("/api/session",json={"key":"wrong"}).status_code==401
        assert client.post("/api/session",json={"key":"test-secret"}).status_code==200
        assert client.get("/api/jobs").status_code==200


def test_host_and_origin_protection(client):
    assert client.post("/api/jobs",json={},headers={"Origin":"https://attacker.test"}).status_code==403
    assert client.get("/",headers={"Host":"attacker.test"}).status_code==400
    assert "HttpOnly" in client.get("/").headers["set-cookie"]
    assert "SameSite=strict" in client.get("/").headers["set-cookie"]


def test_bad_url_and_expired_inspection(client):
    assert client.post("/api/inspect",json={"url":"http://localhost:9999/private"}).status_code==400
    assert client.post("/api/jobs",json={"inspection_id":"missing","format_id":"v1","rights_confirmed":True}).status_code==410


def test_end_to_end_verification_attachment_range_and_delete(client,monkeypatch,info,media):
    fake_download(monkeypatch,media)
    ident=create_job(client,monkeypatch,info)
    job=wait_job(client,ident)
    assert job["status"]=="completed",job
    assert job["verified"]["height"]==180
    response=client.get(f"/api/jobs/{ident}/files/0")
    assert response.status_code==200
    assert response.content==media.read_bytes()
    assert "attachment" in response.headers["content-disposition"]
    partial=client.get(f"/api/jobs/{ident}/files/0",headers={"Range":"bytes=0-31"})
    assert partial.status_code==206
    assert partial.content==media.read_bytes()[:32]
    assert client.get(f"/api/jobs/{ident}/files/-1").status_code==404
    assert client.get(f"/api/jobs/{ident}/files/999").status_code==404
    assert client.delete(f"/api/jobs/{ident}").status_code==204
    assert client.get(f"/api/jobs/{ident}").status_code==404


def test_cancel_retry_and_file_not_ready(client,monkeypatch,info,media):
    monkeypatch.setattr(engine,"download_command",lambda *args:[sys.executable,"-c","import time;time.sleep(30)"])
    ident=create_job(client,monkeypatch,info)
    assert client.get(f"/api/jobs/{ident}/files/0").status_code==409
    assert client.post(f"/api/jobs/{ident}/cancel").status_code==200
    manager=client.app.state.manager
    for _ in range(100):
        if ident not in manager.events:
            break
        time.sleep(.03)
    assert manager.get(ident)["status"]=="cancelled"
    fake_download(monkeypatch,media)
    assert client.post(f"/api/jobs/{ident}/retry").status_code==200
    assert wait_job(client,ident)["status"]=="completed"


def test_cleanup_expires_media(client,monkeypatch,info,media):
    fake_download(monkeypatch,media)
    ident=create_job(client,monkeypatch,info)
    assert wait_job(client,ident)["status"]=="completed"
    manager=client.app.state.manager
    for _ in range(100):
        if ident not in manager.events:break
        time.sleep(.01)
    manager.update(ident,created_epoch=time.time()-90000)
    manager.cleanup()
    assert manager.get(ident)["status"]=="expired"
    assert not (manager.root/ident).exists()
    assert client.get(f"/api/jobs/{ident}/files/0").status_code==409


def test_history_survives_restart(tmp_path):
    manager=JobManager(tmp_path)
    # Insert an interrupted-process snapshot to exercise restart recovery without starting a native process.
    job={"id":"test","status":"downloading","created_epoch":time.time(),"created_at":"today","updated_at":"today"}
    manager.db.execute("INSERT INTO jobs VALUES (?,?)",("test",json.dumps(job)))
    manager.db.commit()
    manager.db.close()
    manager.pool.shutdown()
    restarted=JobManager(tmp_path)
    assert restarted.get("test")["status"]=="interrupted"
    restarted.close()


def test_queued_cancel_can_retry_without_waiting_for_worker(tmp_path,monkeypatch,info,media):
    monkeypatch.setattr(engine,"download_command",lambda *args:[sys.executable,"-c","import time;time.sleep(30)"])
    manager=JobManager(tmp_path,workers=1)
    body=DownloadRequest(inspection_id="i",format_id="v1",audio_id="a1",rights_confirmed=True)
    first=manager.submit(body,info,"https://www.youtube.com/watch?v=BaW_jenozKc")
    second=manager.submit(body,info,"https://www.youtube.com/watch?v=BaW_jenozKc")
    try:
        manager.cancel(second["id"])
        assert second["id"] not in manager.events
        assert manager.retry(second["id"])["status"]=="queued"
    finally:
        manager.close()


@pytest.mark.parametrize("end_ms, expected", [(1000, "completed"), (400, "failed")])
def test_clip_api_history_and_duration(client, monkeypatch, info, media, end_ms, expected):
    fake_download(monkeypatch, media)
    monkeypatch.setattr(engine, "inspect_video", lambda url: info)
    source = client.post("/api/inspect", json={"url": "https://youtu.be/BaW_jenozKc"}).json()
    body = dict(inspection_id=source["inspection_id"], format_id="v1", audio_id="a1",
                output="mp4-h264", rights_confirmed=True, start_ms=0, end_ms=end_ms)
    assert client.post("/api/jobs", json={**body, "end_ms": 1100}).status_code == 400
    response = client.post("/api/jobs", json=body)
    assert response.status_code == 202
    ident = response.json()["id"]
    job = wait_job(client, ident)
    assert job["status"] == expected, job
    selection = client.get("/api/jobs").json()["jobs"][0]["selection"]
    assert selection["start_ms"] == 0 and selection["end_ms"] == end_ms
    assert client.get(f"/api/jobs/{ident}/files/0").status_code == (200 if expected == "completed" else 409)
    if expected == "completed":
        ticket = client.post(f"/api/jobs/{ident}/files/0/ticket").json()
        part = client.get(ticket["url"], headers={"Range": "bytes=0-31"})
        assert part.status_code == 206
        assert part.headers["content-type"] == "video/mp4"
        assert part.content == media.read_bytes()[:32]
