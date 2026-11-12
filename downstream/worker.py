"""Isolated yt-dlp entry point with a measured, bounded HTTP downloader."""
from __future__ import annotations

from collections import deque
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
import time
from urllib.request import Request, build_opener, ProxyHandler

import yt_dlp
from yt_dlp.downloader import PROTOCOL_MAP
from yt_dlp.downloader.http import HttpFD
from yt_dlp.utils import DownloadError


class ConnectionPolicy:
    """One bounded 4 -> 8 trial, retain eight only with >15% measured improvement."""
    def __init__(self):
        self.started = None
        self.baseline = None
        self.connections = 4
        self.decided = False
        self.window = deque()

    def observe(self, now, completed, total):
        if self.started is None:
            self.started = now
        self.window.append((now, completed))
        while len(self.window) > 2 and now - self.window[0][0] > 6:
            self.window.popleft()
        elapsed = now - self.window[0][0]
        speed = max(0, (completed - self.window[0][1]) / elapsed) if elapsed > 0 else 0
        change = None
        age = now - self.started
        if not self.decided and self.baseline is None and age >= 10 and speed > 0 and total - completed > 16 * 1024**2:
            self.baseline = speed
            self.trial_started = now
            self.connections = change = 8
            self.window.clear()
        elif self.baseline is not None and not self.decided and now - self.trial_started >= 10:
            self.decided = True
            if speed < self.baseline * 1.15:
                self.connections = change = 4
        return speed, change


def emit(value):
    print('__DS_PROGRESS__' + json.dumps(value), flush=True)


MODE = "auto"


class AdaptiveHTTPFD(HttpFD):
    def real_download(self, filename, info_dict):
        if MODE != 'auto' or not shutil.which('aria2c') or (info_dict.get('filesize') or 0) < 4 * 1024**2:
            partial = Path(self.temp_name(filename))
            marker = Path(str(partial) + '.aria2')
            if marker.exists():
                partial.unlink(missing_ok=True)
                marker.unlink()
            return super().real_download(filename, info_dict)
        try:
            return self.parallel(filename, info_dict)
        except DownloadError:
            raise
        except Exception:
            # Native HttpFD must not mistake a sparse aria2 partial for a contiguous prefix.
            partial = Path(self.temp_name(filename))
            partial.unlink(missing_ok=True)
            Path(str(partial) + '.aria2').unlink(missing_ok=True)
            print('__DS_TRANSFER__' + json.dumps({'engine':'native','message':'Parallel transfer unavailable; using standard download'}), flush=True)
            time.sleep(3)
            return super().real_download(filename, info_dict)

    def parallel(self, filename, info):
        tmp = Path(self.temp_name(filename)).resolve()
        tmp.parent.mkdir(parents=True, exist_ok=True)
        secret = secrets.token_urlsafe(24)
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        opener = build_opener(ProxyHandler({}))
        def rpc(method, *args):
            body = json.dumps({'jsonrpc':'2.0','id':'downstream','method':'aria2.'+method,'params':['token:'+secret,*args]}).encode()
            with opener.open(Request(f'http://127.0.0.1:{port}/jsonrpc',data=body,headers={'Content-Type':'application/json'}),timeout=2) as response:
                result = json.load(response)
            if 'error' in result:
                raise RuntimeError('Download controller unavailable')
            return result['result']
        args = ['aria2c','--no-conf','--enable-rpc=true','--rpc-listen-all=false',f'--rpc-listen-port={port}',
                f'--rpc-secret={secret}',f'--stop-with-process={os.getpid()}', '--console-log-level=error',
                '--summary-interval=0','--show-console-readout=false','--file-allocation=none',
                '--split=4','--max-connection-per-server=4','--min-split-size=1M','--max-concurrent-downloads=1',
                '--continue=true','--always-resume=true','--auto-file-renaming=false','--allow-overwrite=true',
                '--max-tries=3','--retry-wait=2','--connect-timeout=15','--timeout=20','--max-download-result=1',
                '--input-file=-']
        url = info['url']
        if '\n' in url or '\r' in url:
            raise RuntimeError('Invalid source')
        entries = [url, '  dir='+str(tmp.parent), '  out='+tmp.name]
        headers = dict(info.get('http_headers') or {})
        cookie = self.ydl.cookiejar.get_cookie_header(url)
        if cookie:
            headers['Cookie'] = cookie
        for key, value in headers.items():
            if '\r' not in str(value) and '\n' not in str(value) and '\r' not in key and '\n' not in key:
                entries.append(f'  header={key}: {value}')
        proc = subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,text=True)
        policy = ConnectionPolicy()
        start = time.monotonic()
        last_activity = start
        last_completed = -1
        self.report_destination(filename)
        print('__DS_TRANSFER__' + json.dumps({'engine':'aria2','message':'Auto: parallel HTTP download'}), flush=True)
        try:
            proc.stdin.write('\n'.join(entries)+'\n');proc.stdin.close()
            while True:
                now = time.monotonic()
                if proc.poll() is not None or now - start > 7200:
                    raise RuntimeError('Parallel downloader exited')
                try:
                    items = rpc('tellActive',['gid','completedLength','totalLength','connections'])
                    stopped = rpc('tellStopped',0,1,['gid','status','errorCode','completedLength','totalLength'])
                except Exception:
                    if now - start < 8:
                        time.sleep(.25);continue
                    raise
                if stopped:
                    item = stopped[0]
                    if item['status'] != 'complete':
                        raise RuntimeError('Parallel transfer rejected')
                    total = int(item['completedLength'])
                    if total > (self.params.get('max_filesize') or 8*1024**3):
                        raise DownloadError('Download exceeded the configured size limit')
                    if not tmp.is_file() or tmp.stat().st_size != total:
                        raise RuntimeError('Incomplete parallel file')
                    self.try_rename(str(tmp),filename)
                    self._hook_progress({'status':'finished','filename':filename,'downloaded_bytes':total,'total_bytes':total,'elapsed':now-start},info)
                    return True
                if items:
                    item = items[0];completed = int(item['completedLength']);total = int(item['totalLength'])
                    if max(completed,total) > (self.params.get('max_filesize') or 8*1024**3):
                        raise DownloadError('Download exceeded the configured size limit')
                    if completed != last_completed:
                        last_activity = now;last_completed = completed
                    if now - last_activity > 40:
                        raise RuntimeError('Parallel download stalled')
                    speed, change = policy.observe(now,completed,total)
                    if change:
                        # aria2 restarts connections internally and retains its piece map.
                        rpc('changeOption',item['gid'],{'split':str(change),'max-connection-per-server':str(change)})
                    emit({'downloaded_bytes':completed,'total_bytes':total or None,'speed':speed or None,
                          'eta':(total-completed)/speed if total and speed else None,
                          'connections':int(item.get('connections') or 0),'engine':'aria2'})
                time.sleep(.5)
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill();proc.wait()


if __name__ == '__main__':
    MODE = sys.argv[1]
    PROTOCOL_MAP['http'] = AdaptiveHTTPFD
    PROTOCOL_MAP['https'] = AdaptiveHTTPFD
    yt_dlp.main(sys.argv[2:])
