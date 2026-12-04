"""Zero-dependency production static server & reverse proxy for the GINI frontend.

Serves static files from frontend/ with security headers and proxies /api/* to
the local GINI backend (default http://127.0.0.1:8000), streaming SSE chunks live.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

FRONTEND_DIR = Path(__file__).resolve().parent

HOST = os.environ.get("GINI_FRONTEND_HOST", "127.0.0.1")
PORT = int(os.environ.get("GINI_FRONTEND_PORT", "3000"))
LLM_SERVER_URL = os.environ.get("GINI_LLM_URL", "http://127.0.0.1:8000").rstrip("/")
MAX_PROXY_BODY_BYTES = max(1024, int(os.environ.get("GINI_MAX_BODY_BYTES", str(128 * 1024))))
FRAME_ANCESTORS = os.environ.get("GINI_FRAME_ANCESTORS", "'self'").strip()
CSP_HEADER = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; "
    "connect-src 'self'; "
    "form-action 'self' https://accounts.google.com; "
    f"frame-ancestors {FRAME_ANCESTORS}"
)


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(_NoRedirectHandler())


class GiniFrontendHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(FRONTEND_DIR), **kwargs)

    def end_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
        self.send_header("Permissions-Policy", "geolocation=(), camera=(), microphone=(self)")
        self.send_header("Content-Security-Policy", CSP_HEADER)
        if FRAME_ANCESTORS == "'self'":
            self.send_header("X-Frame-Options", "SAMEORIGIN")
        super().end_headers()

    def list_directory(self, path):
        self.send_error(HTTPStatus.FORBIDDEN, "Directory listing disabled")
        return None

    def do_GET(self):
        if self.path.startswith("/api/"):
            self._proxy("GET")
            return
        clean = self.path.split("?", 1)[0].rstrip("/")
        if clean == "/login":
            self.path = "/login.html" + ("?" + self.path.split("?", 1)[1] if "?" in self.path else "")
        elif clean == "/signup":
            self.path = "/signup.html" + ("?" + self.path.split("?", 1)[1] if "?" in self.path else "")
        super().do_GET()

    def do_POST(self):
        if self.path.startswith("/api/"):
            self._proxy("POST")
        else:
            self.send_error(HTTPStatus.METHOD_NOT_ALLOWED)

    def do_DELETE(self):
        if self.path.startswith("/api/"):
            self._proxy("DELETE")
        else:
            self.send_error(HTTPStatus.METHOD_NOT_ALLOWED)

    def _proxy(self, method: str) -> None:
        target = LLM_SERVER_URL + self.path[4:]  # strip leading "/api"
        try:
            length = int(self.headers.get("Content-Length", "0") or "0")
        except ValueError:
            self.send_error(HTTPStatus.BAD_REQUEST, "Invalid Content-Length")
            return
        if length < 0 or length > MAX_PROXY_BODY_BYTES:
            self.send_error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "Payload too large")
            return
        body = self.rfile.read(length) if length > 0 else None

        headers = {}
        for h_name in ("Content-Type", "Authorization", "Cookie", "Origin", "Accept"):
            if self.headers.get(h_name):
                headers[h_name] = self.headers.get(h_name)
        headers["Connection"] = "close"
        fwd_host = self.headers.get("X-Forwarded-Host") or self.headers.get("Host")
        if fwd_host:
            headers["X-Forwarded-Host"] = fwd_host
        if self.headers.get("X-Forwarded-Proto"):
            headers["X-Forwarded-Proto"] = self.headers["X-Forwarded-Proto"]

        last_err = None
        max_attempts = 2 if method == "GET" else 1
        for attempt in range(max_attempts):
            req = urllib.request.Request(target, data=body, headers=headers, method=method)
            try:
                with _OPENER.open(req, timeout=180) as resp:
                    self.send_response(resp.status)
                    ctype = resp.headers.get("Content-Type", "application/json")
                    self.send_header("Content-Type", ctype)
                    self.send_header("Cache-Control", "no-store" if resp.status >= 300 else "no-cache")
                    if resp.headers.get("Location"):
                        self.send_header("Location", resp.headers["Location"])
                    for sc in resp.headers.get_all("Set-Cookie") or []:
                        self.send_header("Set-Cookie", sc)
                    self.end_headers()

                    if "text/event-stream" in ctype:
                        while True:
                            line = resp.readline()
                            if not line:
                                break
                            self.wfile.write(line)
                            self.wfile.flush()
                    else:
                        while True:
                            chunk = resp.read(8192)
                            if not chunk:
                                break
                            self.wfile.write(chunk)
                            self.wfile.flush()
                    return
            except urllib.error.HTTPError as err:
                payload = err.read()
                self.send_response(err.code)
                if err.headers.get("Location"):
                    self.send_header("Location", err.headers["Location"])
                if err.headers.get("Content-Type"):
                    self.send_header("Content-Type", err.headers["Content-Type"])
                if err.headers.get("Retry-After"):
                    self.send_header("Retry-After", err.headers["Retry-After"])
                for sc in err.headers.get_all("Set-Cookie") or []:
                    self.send_header("Set-Cookie", sc)
                self.end_headers()
                self.wfile.write(payload)
                return
            except Exception as exc:
                last_err = exc
                if attempt + 1 < max_attempts:
                    time.sleep(0.15)
                    continue

        msg = json.dumps({"detail": f"Local GINI LLM server unreachable at {LLM_SERVER_URL}: {last_err}"}).encode("utf-8")
        self.send_response(HTTPStatus.BAD_GATEWAY)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(msg)))
        self.end_headers()
        self.wfile.write(msg)

    def log_message(self, format, *args):
        sys.stderr.write(f"[frontend] {format % args}\n")


def main() -> None:
    server = ThreadingHTTPServer((HOST, PORT), GiniFrontendHandler)
    print(f"GINI Frontend running at http://{HOST}:{PORT}  (proxying /api -> {LLM_SERVER_URL})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping frontend server.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
