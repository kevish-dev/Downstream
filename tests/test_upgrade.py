import pytest
from fastapi.testclient import TestClient
from downstream.app import create_app
from downstream.worker import ConnectionPolicy
from downstream.engine import download_command
from downstream.models import DownloadRequest

def test_policy_trials_and_reverts():
    p=ConnectionPolicy()
    for t in range(11):speed,change=p.observe(t,t*100000,100000000)
    assert change==8
    for t in range(11,21):speed,change=p.observe(t,t*100000,100000000)
    assert change==4 and p.decided

def test_policy_keeps_measured_improvement():
    p=ConnectionPolicy()
    for t in range(11):p.observe(t,t*100000,100000000)
    for t in range(11,21):_,change=p.observe(t,1000000+(t-10)*200000,100000000)
    assert p.connections==8 and p.decided and change is None

def test_auto_worker_entrypoint(info,tmp_path):
    r=DownloadRequest(inspection_id='i',format_id='v1',audio_id='a1',rights_confirmed=True)
    cmd=download_command(r,info,'url',tmp_path,10000000)
    assert cmd[2:4]==['downstream.worker','auto']

def test_vercel_origin_auth_and_ticket(tmp_path,monkeypatch,media):
    monkeypatch.setenv('DOWNSTREAM_API_KEY','test-key')
    monkeypatch.setenv('DOWNSTREAM_ALLOWED_ORIGINS','https://front.vercel.app')
    with TestClient(create_app(tmp_path),base_url='http://localhost') as c:
        headers={'Origin':'https://front.vercel.app','Authorization':'Bearer test-key'}
        response=c.options('/api/jobs',headers={'Origin':'https://front.vercel.app','Access-Control-Request-Method':'POST','Access-Control-Request-Headers':'authorization,content-type'})
        assert response.status_code==200
        assert response.headers['access-control-allow-origin']=='https://front.vercel.app'
        assert c.get('/api/health',headers=headers).status_code==200
        m=c.app.state.manager
        import json,shutil
        (m.root/'fixture').mkdir();shutil.copy(media,m.root/'fixture'/'movie.mp4')
        job={'id':'fixture','status':'completed','artifacts':[{'name':'movie.mp4'}]}
        m.db.execute('INSERT INTO jobs VALUES (?,?)',('fixture',json.dumps(job)));m.db.commit()
        ticket=c.post('/api/jobs/fixture/files/0/ticket',headers=headers).json()
        fresh=TestClient(c.app,base_url='http://localhost')
        assert fresh.get(ticket['url']).status_code==200
        assert fresh.get(ticket['url']+'0').status_code==403
        assert c.post('/api/jobs/fixture/files/0/ticket',headers={'Origin':'https://evil.test','Authorization':'Bearer test-key'}).status_code==403

def test_sparse_partial_removed_before_native_fallback(tmp_path,monkeypatch):
    from downstream import worker
    from yt_dlp.downloader.http import HttpFD
    partial=tmp_path/'movie.part'
    obj=object.__new__(worker.AdaptiveHTTPFD)
    obj.temp_name=lambda filename:str(partial)
    def fail(*args):
        partial.write_bytes(b'incomplete sparse data')
        (tmp_path/'movie.part.aria2').write_bytes(b'piece map')
        raise RuntimeError('range rejected')
    obj.parallel=fail
    monkeypatch.setattr(worker.shutil,'which',lambda name:'/aria2c')
    monkeypatch.setattr(worker.time,'sleep',lambda seconds:None)
    def native(self,*args):
        assert not partial.exists()
        assert not (tmp_path/'movie.part.aria2').exists()
        return True
    monkeypatch.setattr(HttpFD,'real_download',native)
    assert obj.real_download('movie',{'filesize':10000000})
