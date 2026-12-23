"""Short-lived loopback adapter for FFmpeg's open-ended media reads."""
from contextlib import contextmanager
from functools import lru_cache
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import re
import secrets
import ssl
import threading
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener

import certifi

from .models import MediaForbidden, UserError

CHUNK = 1024 * 1024


def media_url(value: str) -> bool:
    try:
        url = urlsplit(value)
        return (url.scheme == "https" and url.port in (None, 443)
                and url.username is None and url.password is None
                and bool(re.fullmatch(r"(?:[a-z0-9-]+\.)+googlevideo\.com", url.hostname or "")))
    except ValueError:
        return False


def direct(track):
    return (media_url(track.get("url") or "") and track.get("protocol") == "https"
            and not track.get("has_drm") and not track.get("fragments"))


class MediaRedirect(HTTPRedirectHandler):
    """Allow CDN handoffs, retaining the byte range and the new signed query."""
    max_redirections = 5
    max_repeats = 1

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not media_url(newurl):
            fp.close()
            raise UserError("YouTube redirected the stream outside its HTTPS media servers.")
        if newurl == req.full_url or newurl in getattr(req, "redirect_dict", {}):
            fp.close()
            raise UserError("YouTube returned a media redirect loop. Inspect the link again.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


@lru_cache(maxsize=1)
def tls_context():
    # macOS framework Python may have no system CA file configured.
    context = ssl.create_default_context()
    context.load_verify_locations(cafile=certifi.where())
    return context


def read_range(track, start, stop):
    if not direct(track):
        raise UserError("Invalid media source for a local range read.")
    headers = {k: v for k, v in (track.get("http_headers") or {}).items()
               if k.lower() in {"user-agent", "referer", "origin", "accept", "accept-language"}}
    headers.update({"Range": f"bytes={start}-{stop}", "Accept-Encoding": "identity"})
    req = Request(track["url"], headers=headers)
    opener = build_opener(MediaRedirect(), HTTPSHandler(context=tls_context()))
    with opener.open(req, timeout=12) as response:
        match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", response.headers.get("Content-Range", ""))
        if response.status == 206 and match:
            first, last, total = map(int, match.groups())
            if first != start or last < first or last > stop or last >= total:
                raise UserError("The media server returned an unexpected byte range.")
        elif response.status == 200 and start == 0 and response.headers.get("Content-Length"):
            total = int(response.headers["Content-Length"])
            last = min(total - 1, stop)
        else:
            raise UserError("The media server did not support seeking on this stream.")
        data = response.read(last - start + 1)
        if not data or len(data) != last - start + 1:
            raise UserError("The media server returned an incomplete byte range.")
        return data, total


class RangeHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        track = self.server.routes.get(self.path)
        if not track:
            self.send_error(404)
            return
        match = re.fullmatch(r"bytes=(\d{1,20})-(\d{0,20})", self.headers.get("Range", "bytes=0-"))
        if not match:
            self.send_error(416)
            return
        start = int(match[1])
        end = int(match[2]) if match[2] else None
        if end is not None and end < start:
            self.send_error(416)
            return
        sent = False
        while not self.server.closing.is_set():
            stop = start + CHUNK - 1
            try:
                data, size = read_range(track, start, min(stop, end) if end is not None else stop)
            except (OSError, HTTPException, ValueError, UserError, EOFError) as exc:
                if isinstance(exc, HTTPError):
                    exc.close()
                    if exc.code == 403:
                        self.server.failure = MediaForbidden("Media server returned HTTP 403.")
                    elif 300 <= exc.code < 400:
                        self.server.failure = UserError(f"Media redirect failed (HTTP {exc.code}). Inspect the link again.")
                    else:
                        self.server.failure = UserError(f"Media server returned HTTP {exc.code}.")
                elif isinstance(exc, UserError):
                    self.server.failure = exc
                else:
                    self.server.failure = UserError(f"The media range request failed ({type(exc).__name__}).")
                if not sent:
                    self.send_error(502)
                return
            try:
                if not sent:
                    end = min(end, size - 1) if end is not None else size - 1
                    self.send_response(206 if "Range" in self.headers else 200)
                    if "Range" in self.headers:
                        self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                    self.send_header("Content-Length", str(end - start + 1))
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Content-Type", "application/octet-stream")
                    self.end_headers()
                    sent = True
                self.wfile.write(data)
            except OSError:
                return  # FFmpeg sought elsewhere or stopped reading.
            start += len(data)
            if start > end:
                return


@contextmanager
def local_tracks(tracks):
    if not tracks or not all(direct(track) for track in tracks):
        raise UserError("No compatible direct tracks were available for local seeking.")
    try:
        server = ThreadingHTTPServer(("127.0.0.1", 0), RangeHandler)
    except OSError as exc:
        raise UserError("Could not start the local media reader.") from exc
    with server:
        server.routes = {"/" + secrets.token_urlsafe(24): track for track in tracks}
        server.closing = threading.Event()
        server.failure = None
        thread = threading.Thread(target=server.serve_forever, args=(.05,), daemon=True)
        thread.start()
        try:
            yield [dict(track, url=f"http://127.0.0.1:{server.server_port}{path}",
                        protocol="http", http_headers={}) for path, track in server.routes.items()]
        except UserError as exc:
            if server.failure:
                raise server.failure from exc
            raise
        finally:
            server.closing.set()
            server.shutdown()
            thread.join()
