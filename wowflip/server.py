"""Small HTTP API for sync helpers on other PCs (standard library only).

    GET  /                  latest.html report, for a browser
    GET  /health            {"ok": true, "feed_age_minutes": ...}
    GET  /api/v1/feed       the latest flip feed (JSON)
    POST /api/v1/bankroll   {"characters": {"Name - Realm": {"gold": copper, "seen": epoch}}}
    POST /api/v1/addon-scan {"scans": [...]}: Auction House scans made in game, from
                            WoWFlipDB.scans (see addon_scan.py); added to the history
    POST /api/v1/history    a wowflip.sqlite file, to import a PC's scan history
                            (needs WOWFLIP_API_TOKEN; `wowflip push-history`)

If WOWFLIP_API_TOKEN is set, /api/ calls need `Authorization: Bearer <token>`.
Meant for a home network; do not expose it to the internet.
"""

from __future__ import annotations

import hmac
import json
import logging
import re
import threading
from http.cookies import SimpleCookie
from urllib.parse import parse_qs
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from wowflip.bankroll import apply_game_bankroll
from wowflip.config import Config, GOLD
from wowflip.feed import feed_age_minutes, feed_path, load_feed

log = logging.getLogger("wowflip")
MAX_BODY = 256 * 1024


LOCKED_PAGE = (
    b"<!doctype html><meta charset=utf-8><title>WoW Flip report</title>"
    b"<p>This report needs the API token. Open this page once as "
    b"<code>/?token=YOUR_WOWFLIP_API_TOKEN</code>; your browser remembers it after that.</p>"
)


def make_handler(cfg: Config):
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        server_version = "wowflip"

        def log_message(self, fmt, *args):
            line = re.sub(r"token=[^\s&\"]*", "token=***", fmt % args)
            log.info("api %s - %s", self.address_string(), line)

        def _send(self, code: int, body: bytes, ctype: str = "application/json", extra: dict | None = None):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-cache")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, code: int, data, extra: dict | None = None):
            self._send(code, json.dumps(data, separators=(",", ":")).encode(), extra=extra)

        def _token_ok(self) -> bool:
            got = self.headers.get("Authorization", "")
            return hmac.compare_digest(got.encode(), f"Bearer {cfg.api_token}".encode())

        def _authorized(self) -> bool:
            if not cfg.api_token:
                return True
            ok = self._token_ok()
            if not ok:
                self._json(401, {"error": "missing or wrong API token"})
            return ok

        def _report_access(self) -> dict | None:
            """Headers to send with the report, or None if the viewer may not see it.

            With an API token set, the browser report needs it too (the server may
            sit behind a reverse proxy on the internet). Open /?token=... once; a
            cookie remembers it.
            """
            if not cfg.api_token:
                return {}
            want = cfg.api_token.encode()
            query = parse_qs(self.path.partition("?")[2]).get("token", [""])[0]
            if query and hmac.compare_digest(query.encode(), want):
                return {"Set-Cookie": f"wowflip_token={cfg.api_token}; Max-Age=31536000; Path=/; HttpOnly; SameSite=Strict"}
            cookie = SimpleCookie(self.headers.get("Cookie", ""))
            if "wowflip_token" in cookie and hmac.compare_digest(cookie["wowflip_token"].value.encode(), want):
                return {}
            return {} if self._token_ok() else None

        def _drain(self, length: int) -> None:
            left = min(max(length, 0), 4 * 1024**3)
            while left:
                chunk = self.rfile.read(min(left, 1024 * 1024))
                if not chunk:
                    break
                left -= len(chunk)

        def _feed(self):
            path = feed_path(cfg)
            if not path.is_file():
                return None
            return load_feed(path)

        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            if path == "/health":
                try:
                    feed = self._feed()
                except ValueError:
                    feed = None
                age = round(feed_age_minutes(feed), 1) if feed else None
                return self._json(200, {"ok": True, "has_feed": feed is not None, "feed_age_minutes": age})
            if path == "/api/v1/feed":
                if not self._authorized():
                    return
                try:
                    feed = self._feed()
                except ValueError as exc:
                    return self._json(500, {"error": str(exc)})
                if feed is None:
                    return self._json(503, {"error": "no scan has finished yet"})
                etag = f'"{feed["generated_at"]}"'
                if self.headers.get("If-None-Match") == etag:
                    self.send_response(304)
                    self.send_header("ETag", etag)
                    self.end_headers()
                    return
                return self._json(200, feed, {"ETag": etag})
            if path in ("/", "/index.html"):
                extra = self._report_access()
                if extra is None:
                    return self._send(401, LOCKED_PAGE, "text/html; charset=utf-8")
                report = cfg.report_dir / "latest.html"
                if report.is_file():
                    return self._send(200, report.read_bytes(), "text/html; charset=utf-8", extra)
                return self._send(200, b"<p>No scan has finished yet.</p>", "text/html; charset=utf-8", extra)
            self._json(404, {"error": "not found"})

        def do_POST(self):
            path, _, query = self.path.partition("?")
            if path == "/api/v1/history":
                return self._import_history("replace=1" in query.split("&"))
            if path == "/api/v1/addon-scan":
                return self._addon_scan()
            if path not in ("/api/v1/bankroll", "/api/v1/vendor-prices"):
                return self._json(404, {"error": "not found"})
            if not self._authorized():
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = -1
            if length < 0 or length > MAX_BODY:
                return self._json(413, {"error": "body too large"})
            if path == "/api/v1/vendor-prices":
                return self._vendor_prices(length)
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
                chars = body["characters"]
                if not isinstance(chars, dict):
                    raise TypeError
            except (ValueError, KeyError, TypeError):
                return self._json(400, {"error": 'expected {"characters": {...}}'})
            with lock:
                gold = apply_game_bankroll(cfg, chars)
                current = cfg.bankroll_copper() / GOLD
            self._json(200, {"updated": gold is not None, "bankroll_gold": round(current, 4)})

        def _addon_scan(self):
            from wowflip.addon_scan import MAX_SCAN_BODY, import_scans

            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = -1
            if cfg.api_token and not self._token_ok():
                self._drain(length)
                return self._json(401, {"error": "missing or wrong API token"})
            if length < 0 or length > MAX_SCAN_BODY:
                self._drain(length)
                return self._json(413, {"error": "body too large"})
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
                scans = body["scans"]
                if not isinstance(scans, list):
                    raise TypeError
            except (ValueError, KeyError, TypeError):
                return self._json(400, {"error": 'expected {"scans": [...]}'})
            self._json(200, import_scans(cfg, scans))

        def _vendor_prices(self, length: int):
            """Vendor sell prices the addon read in game: {"prices": {"item id": [copper, seen_at]}}."""
            from wowflip.sync import save_vendor_prices

            try:
                body = json.loads(self.rfile.read(length) or b"{}")
                prices = {}
                for item_id, (price, seen) in body["prices"].items():
                    item_id, price, seen = int(item_id), int(price), int(seen)
                    if item_id > 0 and price >= 0:
                        prices[item_id] = (price, seen)
            except (ValueError, KeyError, TypeError, AttributeError):
                return self._json(400, {"error": 'expected {"prices": {"item id": [copper, seen_at]}}'})
            self._json(200, {"changed": save_vendor_prices(cfg, prices)})

        def _import_history(self, replace_newer: bool):
            from wowflip.history import HistoryError, install_history, receive_upload

            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = -1
            if not cfg.api_token or not self._token_ok():
                self._drain(length)  # so the client sees the answer, not a reset connection
                if not cfg.api_token:  # never let an open LAN port overwrite the history
                    return self._json(403, {"error": "set WOWFLIP_API_TOKEN on the server to allow imports"})
                return self._json(401, {"error": "missing or wrong API token"})
            upload = None
            try:
                upload = receive_upload(cfg, self.rfile, length)
                info = install_history(cfg, upload, replace_newer)
            except HistoryError as exc:
                return self._json(409 if "already has more" in str(exc) else 400, {"error": str(exc)})
            finally:
                if upload is not None:
                    upload.unlink(missing_ok=True)
            self._json(200, info)

    return Handler


def serve(cfg: Config) -> None:
    httpd = ThreadingHTTPServer((cfg.server.host, cfg.server.port), make_handler(cfg))
    where = f"http://{cfg.server.host}:{cfg.server.port}"
    log.info("API listening on %s%s", where, "" if cfg.api_token else " (no API token set)")
    try:
        httpd.serve_forever()
    finally:
        httpd.server_close()
