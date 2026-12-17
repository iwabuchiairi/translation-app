"""画面（Web）。Python 標準の http.server だけで作る（追加の依存なし）。

- 受け付けるのは config の allow に入る送信元だけ（層1：公開範囲）。
- 画面は外部のファイル（CDN・Webフォント）を一切読まない。CSP でも外部読み込みを禁止する。
"""
from __future__ import annotations

import ipaddress
import json
import logging
import mimetypes
import socketserver
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import cv2

log = logging.getLogger("server")

CSP = ("default-src 'self'; img-src 'self' blob:; connect-src 'self'; "
       "style-src 'self'; script-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")


class JpegCache:
    """最新フレームの JPEG を1回だけ作って、複数の画面で使い回す。"""

    def __init__(self, store, width: int = 960, quality: int = 70):
        self.store, self.width, self.quality = store, width, quality
        self._lock = threading.Lock()
        self._id, self._jpg = -1, b""

    def get(self, last_id: int) -> tuple[bytes, int]:
        frame, fid = self.store.wait_newer(last_id, timeout=1.0)
        if frame is None:
            return b"", last_id
        with self._lock:
            if fid != self._id:
                h, w = frame.shape[:2]
                if w > self.width:
                    frame = cv2.resize(frame, (self.width, int(h * self.width / w)), interpolation=cv2.INTER_AREA)
                ok, jpg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, self.quality])
                if ok:
                    self._id, self._jpg = fid, jpg.tobytes()
            return self._jpg, self._id


class _Server(ThreadingHTTPServer):
    """標準の HTTPServer は起動時に socket.getfqdn() で自分の名前を名前解決する。
    設定によっては DNS への問い合わせ（外向きの通信）になるため、それを飛ばす。
    （フェーズ1の棚卸しで、アプリ内の監視が見つけたもの）"""

    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        self.server_name = "localhost"
        self.server_port = self.server_address[1]


def make_server(app, cfg: dict, web_dir: Path) -> ThreadingHTTPServer:
    allow = [ipaddress.ip_network(n, strict=False) for n in cfg.get("allow", ["127.0.0.1/32"])]
    jpeg = JpegCache(app.store)

    class Handler(BaseHTTPRequestHandler):
        server_version = "kazashite"
        sys_version = ""

        def log_message(self, fmt, *args):  # 画面のポーリングで記録が埋まらないように
            log.debug("%s %s", self.address_string(), fmt % args)

        # ---- 共通 ----
        def _allowed(self) -> bool:
            try:
                ip = ipaddress.ip_address(self.client_address[0].split("%")[0])
                if ip.version == 6 and ip.ipv4_mapped:
                    ip = ip.ipv4_mapped
            except ValueError:
                return False
            return any(ip in n for n in allow)

        def _headers(self, status: int, ctype: str, length: int | None = None, extra: dict | None = None):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", CSP)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            if length is not None:
                self.send_header("Content-Length", str(length))
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()

        def _json(self, obj, status: int = 200):
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self._headers(status, "application/json; charset=utf-8", len(body))
            self.wfile.write(body)

        def _body(self) -> dict:
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0 or n > 10_000:
                return {}
            try:
                return json.loads(self.rfile.read(n) or b"{}")
            except json.JSONDecodeError:
                return {}

        # ---- GET ----
        def do_GET(self):
            if not self._allowed():
                self.send_error(HTTPStatus.FORBIDDEN)
                return
            path = self.path.split("?", 1)[0]
            if path == "/stream.mjpg":
                return self._stream()
            if path == "/api/state":
                return self._json(app.state())
            if path == "/snapshot.jpg":
                jpg = app.engine.frozen_jpeg
                if not jpg:
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return
                self._headers(200, "image/jpeg", len(jpg))
                self.wfile.write(jpg)
                return
            self._static("index.html" if path == "/" else path.lstrip("/"))

        def _static(self, rel: str):
            p = (web_dir / rel).resolve()
            if web_dir.resolve() not in p.parents or not p.is_file():
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            data = p.read_bytes()
            ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype.endswith("javascript"):
                ctype += "; charset=utf-8"
            self._headers(200, ctype, len(data))
            self.wfile.write(data)

        def _stream(self):
            boundary = "frame"
            self._headers(200, f"multipart/x-mixed-replace; boundary={boundary}")
            last, period = -1, 1 / 12
            try:
                while True:
                    t0 = time.monotonic()
                    jpg, last = jpeg.get(last)
                    if jpg:
                        self.wfile.write(f"--{boundary}\r\nContent-Type: image/jpeg\r\n"
                                         f"Content-Length: {len(jpg)}\r\n\r\n".encode() + jpg + b"\r\n")
                    rest = period - (time.monotonic() - t0)
                    if rest > 0:
                        time.sleep(rest)
            except (BrokenPipeError, ConnectionResetError):
                pass

        # ---- POST ----
        def do_POST(self):
            if not self._allowed():
                self.send_error(HTTPStatus.FORBIDDEN)
                return
            path = self.path.split("?", 1)[0]
            if path == "/api/identify":
                return self._json(app.engine.identify().to_dict())
            if path == "/api/resume":
                app.engine.resume()
                return self._json({"ok": True})
            if path == "/api/speak":
                app.engine.speak_again()
                return self._json({"ok": True})
            if path == "/api/options":
                app.engine.set_options(self._body())
                return self._json(app.engine.state()["options"])
            self.send_error(HTTPStatus.NOT_FOUND)

    srv = _Server((cfg.get("host", "0.0.0.0"), int(cfg.get("port", 8080))), Handler)
    srv.daemon_threads = True
    return srv
