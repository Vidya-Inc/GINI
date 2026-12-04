"""Local AI server for GINI (Python stdlib only — zero external deps, zero cloud APIs).

Combines Path A local capabilities:
  1. Instant fast-path (greetings, time, date, abilities)
  2. Strict exact math (shunting-yard RPN, no eval)
  3. Persistent per-user SQLite memory (/memory/{user_id} + recall in prompts)
  4. Offline keyword RAG over server/data/documents/*.md|*.txt (/docs/local)
  5. Local LLM inference via Ollama (gini-1.5b Modelfile / qwen2.5:1.5b) or llama.cpp
"""
import json
import os
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import uuid
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Deque, Dict, List, Optional, Tuple
from collections import deque

from auth_store import AuthStore
from fast_tools import try_fastpath, try_math
from local_docs import list_local_docs, search_local_docs
from memory_store import MemoryStore, try_memory_intent
from versioning import check_github_release, get_version_info

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("GINI_DATA_DIR", str(BASE_DIR / "data")))


def _load_env_file(env_file: Path) -> None:
    if not env_file.is_file():
        return
    for line in env_file.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


# Load persistent user data .env first (survives desktop app upgrades), then repo server/.env
_load_env_file(DATA_DIR / ".env")
_load_env_file(BASE_DIR / ".env")

DOCS_DIR = Path(os.environ.get("GINI_DOCS_DIR", str(DATA_DIR / "documents")))
DB_PATH = Path(os.environ.get("GINI_DB_PATH", str(DATA_DIR / "gini.db")))

HOST = os.environ.get("GINI_HOST", "127.0.0.1")
PORT = int(os.environ.get("GINI_PORT", "8000"))
RUNTIME = os.environ.get("GINI_RUNTIME", "ollama").strip().lower()
OLLAMA_URL = os.environ.get("GINI_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
LLAMACPP_URL = os.environ.get("GINI_LLAMACPP_URL", "http://127.0.0.1:8080").rstrip("/")
MODEL = os.environ.get("GINI_MODEL", "gini-1.5b").strip()
TEMPERATURE = float(os.environ.get("GINI_TEMPERATURE", "0.7"))
MAX_TOKENS = int(os.environ.get("GINI_MAX_TOKENS", "1024"))
NUM_CTX = int(os.environ.get("GINI_NUM_CTX", "2048"))
NUM_GPU = int(os.environ.get("GINI_NUM_GPU", "0"))
TIMEOUT_S = float(os.environ.get("GINI_TIMEOUT", "180"))
MAX_HISTORY = int(os.environ.get("GINI_MAX_HISTORY", "20"))
CORS_ORIGINS = [
    o.strip()
    for o in os.environ.get("GINI_CORS_ORIGINS", "http://127.0.0.1:3000,http://localhost:3000").split(",")
    if o.strip()
]
REQUIRE_AUTH = os.environ.get("GINI_REQUIRE_AUTH", "true").strip().lower() in ("1", "true", "yes")
SESSION_COOKIE = "gini_session"
COOKIE_SECURE_MODE = os.environ.get("GINI_COOKIE_SECURE", "auto").strip().lower()
MAX_BODY_BYTES = max(1024, int(os.environ.get("GINI_MAX_BODY_BYTES", str(64 * 1024))))
CHAT_RATE_LIMIT = int(os.environ.get("GINI_CHAT_RATE_LIMIT_PER_MIN", "30"))
AUTH_RATE_LIMIT = int(os.environ.get("GINI_AUTH_RATE_LIMIT_PER_MIN", "30"))
FRAME_OPTIONS = os.environ.get("GINI_FRAME_OPTIONS", "SAMEORIGIN").strip()

DEFAULT_SYSTEM_PROMPT = os.environ.get(
    "GINI_SYSTEM_PROMPT",
    (
        "You are GINI, VIDYA's local AI assistant. Be clear, honest, and concise. "
        "Mirror the user's language (English or Hinglish). Never invent facts or "
        "claim capabilities you do not have."
    ),
)

STORE = MemoryStore(DB_PATH)
AUTH = AuthStore(DB_PATH)
_ACTIVE_STREAMS: Dict[str, threading.Event] = {}
_STREAMS_LOCK = threading.Lock()


class SlidingRateLimiter:
    def __init__(self, max_requests: int, window_s: float = 60.0):
        self.max_requests = max_requests
        self.window_s = window_s
        self._hits: Dict[str, Deque[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        if self.max_requests <= 0:
            return True
        now = time.monotonic()
        cutoff = now - self.window_s
        with self._lock:
            q = self._hits.get(key)
            if q is None:
                q = deque()
                self._hits[key] = q
            while q and q[0] < cutoff:
                q.popleft()
            if len(q) >= self.max_requests:
                return False
            q.append(now)
            return True


_CHAT_LIMITER = SlidingRateLimiter(CHAT_RATE_LIMIT, 60.0)
_AUTH_LIMITER = SlidingRateLimiter(AUTH_RATE_LIMIT, 60.0)


def register_stream(request_id: str) -> threading.Event:
    ev = threading.Event()
    with _STREAMS_LOCK:
        _ACTIVE_STREAMS[request_id] = ev
    return ev


def cancel_stream(request_id: str) -> bool:
    with _STREAMS_LOCK:
        ev = _ACTIVE_STREAMS.get(request_id)
    if ev is None:
        return False
    ev.set()
    return True


def unregister_stream(request_id: str) -> None:
    with _STREAMS_LOCK:
        _ACTIVE_STREAMS.pop(request_id, None)


def extract_user_message(payload: dict) -> str:
    single = payload.get("message")
    if isinstance(single, str) and single.strip():
        return single.strip()
    raw_messages = payload.get("messages")
    if isinstance(raw_messages, list):
        for item in reversed(raw_messages):
            if isinstance(item, dict) and item.get("role") == "user":
                content = item.get("content")
                if isinstance(content, str) and content.strip():
                    return content.strip()
    raise ValueError("Provide a non-empty 'message' or 'messages' array.")


def build_context(
    payload: dict, user_id: str, session_id: str, latest_msg: str
) -> Tuple[List[dict], bool]:
    """Assemble [system (+ memory + local_docs), ...turns]. Returns (messages, docs_used)."""
    system_parts = [DEFAULT_SYSTEM_PROMPT]

    mem_ctx = STORE.build_user_memory_context(user_id, query=latest_msg, limit=8)
    if mem_ctx:
        system_parts.append(mem_ctx)

    doc_hits = search_local_docs(DOCS_DIR, latest_msg, limit=3)
    if doc_hits:
        system_parts.append(
            "Relevant excerpts from the user's local documents (prefer these and cite the file name):\n"
            + "\n".join(f"[{h['source']} #{h['chunk']}] {h['text']}" for h in doc_hits)
        )

    turns: List[dict] = []
    raw_messages = payload.get("messages")
    if isinstance(raw_messages, list):
        for item in raw_messages[-MAX_HISTORY:]:
            if not isinstance(item, dict):
                continue
            role = item.get("role")
            content = item.get("content")
            if role in ("user", "assistant") and isinstance(content, str) and content.strip():
                turns.append({"role": role, "content": content.strip()})
    else:
        history = STORE.get_history(session_id, limit=MAX_HISTORY)
        turns.extend(history)

    if not turns or turns[-1]["role"] != "user" or turns[-1]["content"] != latest_msg:
        turns.append({"role": "user", "content": latest_msg})

    return [{"role": "system", "content": "\n\n".join(system_parts)}, *turns], bool(doc_hits)


def check_runtime_health() -> dict:
    """Check local runtime, model, database, and document store."""
    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    docs_count = len(list_local_docs(DOCS_DIR))

    if RUNTIME == "llamacpp":
        try:
            req = urllib.request.Request(f"{LLAMACPP_URL}/health", method="GET")
            with urllib.request.urlopen(req, timeout=3.0) as resp:
                ok = resp.status == 200
            return {
                "status": "healthy" if ok else "degraded",
                "runtime": "llamacpp",
                "local_model": MODEL,
                "checks": {"runtime": ok, "ollama": None, "model": ok, "database": True},
                "installed_models": [MODEL] if ok else [],
                "local_docs_count": docs_count,
            }
        except Exception as exc:
            return {
                "status": "degraded",
                "runtime": "llamacpp",
                "local_model": MODEL,
                "checks": {"runtime": False, "ollama": None, "model": False, "database": True},
                "installed_models": [],
                "local_docs_count": docs_count,
                "detail": f"llama-server unreachable at {LLAMACPP_URL}: {exc}",
            }

    try:
        req = urllib.request.Request(f"{OLLAMA_URL}/api/tags", method="GET")
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        installed = [m.get("name", "") for m in data.get("models", []) if m.get("name")]
        model_ok = any(m == MODEL or m.startswith(f"{MODEL}:") for m in installed)
        fallback_ok = any(m == "qwen2.5:1.5b" or m.startswith("qwen2.5:1.5b") for m in installed)
        active = MODEL if model_ok else ("qwen2.5:1.5b" if fallback_ok else MODEL)
        return {
            "status": "healthy" if (model_ok or fallback_ok) else "degraded",
            "runtime": "ollama",
            "local_model": active,
            "checks": {
                "runtime": True,
                "ollama": True,
                "model": model_ok or fallback_ok,
                "database": True,
            },
            "installed_models": installed,
            "local_docs_count": docs_count,
        }
    except Exception as exc:
        return {
            "status": "degraded",
            "runtime": "ollama",
            "local_model": MODEL,
            "checks": {"runtime": False, "ollama": False, "model": False, "database": True},
            "installed_models": [],
            "local_docs_count": docs_count,
            "detail": f"Ollama unreachable at {OLLAMA_URL}: {exc}",
        }


def resolve_ollama_model() -> str:
    health = check_runtime_health()
    installed = health.get("installed_models") or []
    if any(m == MODEL or m.startswith(f"{MODEL}:") for m in installed):
        return MODEL
    if "qwen2.5:1.5b" in installed and "GINI_MODEL" not in os.environ:
        return "qwen2.5:1.5b"
    return MODEL


def _upstream_request(messages: List[dict], stream: bool) -> Tuple[urllib.request.Request, str]:
    if RUNTIME == "llamacpp":
        body = {
            "model": MODEL,
            "messages": messages,
            "temperature": TEMPERATURE,
            "max_tokens": MAX_TOKENS,
            "stream": stream,
        }
        url = f"{LLAMACPP_URL}/v1/chat/completions"
        active_model = MODEL
    else:
        active_model = resolve_ollama_model()
        body = {
            "model": active_model,
            "messages": messages,
            "stream": stream,
            "options": {
                "temperature": TEMPERATURE,
                "num_predict": MAX_TOKENS,
                "num_ctx": NUM_CTX,
                "num_gpu": NUM_GPU,
            },
        }
        url = f"{OLLAMA_URL}/api/chat"

    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    return req, active_model


def generate_once(messages: List[dict]) -> Tuple[str, str]:
    req, active_model = _upstream_request(messages, stream=False)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        raise RuntimeError(f"{RUNTIME} HTTP {exc.code}: {detail}") from exc
    except Exception as exc:
        raise RuntimeError(
            f"Local runtime '{RUNTIME}' is unavailable ({exc}). "
            f"Start Ollama or llama-server with '{active_model}'."
        ) from exc

    if RUNTIME == "llamacpp":
        choices = data.get("choices") or []
        text = ((choices[0].get("message") or {}).get("content") or "").strip() if choices else ""
    else:
        if data.get("error"):
            raise RuntimeError(str(data["error"]))
        text = ((data.get("message") or {}).get("content") or "").strip()

    if not text:
        raise RuntimeError(f"{RUNTIME} returned an empty response")
    return text, active_model


def stream_tokens(messages: List[dict], cancel_ev: threading.Event, docs_used: bool):
    req, active_model = _upstream_request(messages, stream=True)
    source = RUNTIME + ("+local-docs" if docs_used else "")
    yield ("meta", {"source": source, "model": active_model})

    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
            for raw_line in resp:
                if cancel_ev.is_set():
                    break
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                if RUNTIME == "llamacpp":
                    if not line.startswith("data:"):
                        continue
                    payload = line[5:].strip()
                    if payload == "[DONE]":
                        break
                    data = json.loads(payload)
                    choices = data.get("choices") or []
                    delta = ((choices[0].get("delta") or {}).get("content") or "") if choices else ""
                    if delta:
                        yield ("token", {"t": delta})
                else:
                    data = json.loads(line)
                    if data.get("error"):
                        raise RuntimeError(str(data["error"]))
                    chunk = (data.get("message") or {}).get("content") or ""
                    if chunk:
                        yield ("token", {"t": chunk})
                    if data.get("done"):
                        break
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        raise RuntimeError(f"{RUNTIME} HTTP {exc.code}: {detail}") from exc
    except Exception as exc:
        raise RuntimeError(
            f"Local runtime '{RUNTIME}' is unavailable ({exc}). "
            f"Start Ollama or llama-server with '{active_model}'."
        ) from exc


def try_instant_reply(message: str, user_id: str) -> Optional[Tuple[str, str]]:
    """Run offline fast-path, strict math, and memory commands before touching the LLM."""
    fast = try_fastpath(message)
    if fast is not None:
        return fast, "fastpath"
    math_ans = try_math(message)
    if math_ans is not None:
        return math_ans, "math"
    mem_ans = try_memory_intent(message, STORE, user_id)
    if mem_ans is not None:
        return mem_ans, "memory"
    return None


class GiniServerHandler(BaseHTTPRequestHandler):
    def _send_cors(self) -> None:
        origin = (self.headers.get("Origin") or "").strip()
        if "*" in CORS_ORIGINS:
            self.send_header("Access-Control-Allow-Origin", "*")
        elif origin and origin in CORS_ORIGINS:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Credentials", "true")
            self.send_header("Vary", "Origin")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-API-Key, Authorization")

    def _session_token(self) -> str:
        raw_cookie = self.headers.get("Cookie") or ""
        if raw_cookie:
            jar = SimpleCookie()
            try:
                jar.load(raw_cookie)
                if SESSION_COOKIE in jar:
                    val = jar[SESSION_COOKIE].value.strip()
                    if val:
                        return val
            except Exception:
                pass
        auth = (self.headers.get("Authorization") or "").strip()
        if auth.lower().startswith("bearer "):
            return auth[7:].strip()
        return ""

    def _effective_proto(self) -> str:
        proto = (self.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower()
        if proto in ("http", "https"):
            return proto
        host_hdr = (self.headers.get("X-Forwarded-Host") or self.headers.get("Host") or "").strip().lower()
        if host_hdr.endswith((".hf.space", ".trycloudflare.com", ".onrender.com", ".up.railway.app", ".vercel.app", ".ngrok-free.app")):
            return "https"
        origin = (self.headers.get("Origin") or "").strip().lower()
        if origin.startswith("https://"):
            return "https"
        return "http"

    def _cookie_header(self, token: str, max_age: int = 30 * 86400) -> str:
        proto = self._effective_proto()
        is_secure = COOKIE_SECURE_MODE == "true" or (
            COOKIE_SECURE_MODE != "false" and proto == "https"
        )
        secure = "; Secure" if is_secure else ""
        return f"{SESSION_COOKIE}={token}; HttpOnly; Path=/; SameSite=Lax; Max-Age={max_age}{secure}"

    def _send_security_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
        self.send_header("Permissions-Policy", "geolocation=(), camera=(), microphone=(self)")
        if FRAME_OPTIONS:
            self.send_header("X-Frame-Options", FRAME_OPTIONS)

    def _client_ip(self) -> str:
        fwd = (self.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
        if fwd:
            return fwd
        return self.client_address[0] if self.client_address else "unknown"

    def _check_csrf_origin(self) -> bool:
        origin = (self.headers.get("Origin") or "").strip().rstrip("/")
        if not origin:
            return True
        if origin in CORS_ORIGINS:
            return True
        parsed_origin = urllib.parse.urlparse(origin)
        req_host = (self.headers.get("X-Forwarded-Host") or self.headers.get("Host") or "").strip()
        return bool(req_host and parsed_origin.netloc.lower() == req_host.lower())

    def _rp_context(self) -> Tuple[str, str]:
        origin = (self.headers.get("Origin") or "").strip().rstrip("/")
        if origin:
            parsed = urllib.parse.urlparse(origin)
            return (parsed.hostname or "localhost"), origin
        host_hdr = (self.headers.get("X-Forwarded-Host") or self.headers.get("Host") or "localhost:3000").strip()
        proto = (self.headers.get("X-Forwarded-Proto") or "http").strip()
        rp_id = host_hdr.split(":")[0]
        return rp_id, f"{proto}://{host_hdr}"

    def _resolve_auth_user(self) -> Tuple[Optional[dict], bool]:
        """Return (user_dict_or_none, had_session_token)."""
        token = self._session_token()
        if not token:
            return None, False
        return AUTH.verify_token(token), True

    def _send_json(
        self, status: int, body, set_cookie: Optional[str] = None, extra_headers: Optional[Dict[str, str]] = None
    ) -> None:
        raw = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self._send_cors()
        self._send_security_headers()
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        if set_cookie:
            self.send_header("Set-Cookie", set_cookie)
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _send_redirect(self, location: str, set_cookie: Optional[str] = None) -> None:
        self.send_response(302)
        self._send_security_headers()
        self.send_header("Location", location)
        self.send_header("Cache-Control", "no-store")
        if set_cookie:
            self.send_header("Set-Cookie", set_cookie)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _google_redirect_uri(self) -> str:
        explicit = os.environ.get("GINI_GOOGLE_REDIRECT_URI", "").strip()
        if explicit:
            return explicit
        host_hdr = (self.headers.get("X-Forwarded-Host") or self.headers.get("Host") or "127.0.0.1:3000").strip()
        proto = self._effective_proto()
        prefix = "/api" if self.headers.get("X-Forwarded-Host") else ""
        return f"{proto}://{host_hdr}{prefix}/auth/google/callback"

    def _read_json(self) -> Tuple[Optional[dict], int]:
        raw_len = (self.headers.get("Content-Length") or "0").strip()
        try:
            length = int(raw_len)
        except ValueError:
            return None, 400
        if length < 0:
            return None, 400
        if length > MAX_BODY_BYTES:
            return None, 413
        raw = self.rfile.read(length) if length > 0 else b"{}"
        try:
            obj = json.loads(raw.decode("utf-8"))
            if not isinstance(obj, dict):
                return None, 400
            return obj, 200
        except Exception:
            return None, 400

    def _sse(self, event: str, data: dict) -> None:
        frame = f"event: {event}\ndata: {json.dumps(data)}\n\n".encode("utf-8")
        self.wfile.write(frame)
        self.wfile.flush()

    def do_OPTIONS(self) -> None:
        self.send_response(HTTPStatus.NO_CONTENT)
        self._send_cors()
        self._send_security_headers()
        self.end_headers()

    def _log_server_error(self, exc: Exception) -> None:
        try:
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            log_path = DATA_DIR / "server.log"
            with log_path.open("a", encoding="utf-8") as f:
                f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {self.command} {self.path}: {exc!r}\n")
                f.write(traceback.format_exc() + "\n")
        except Exception:
            pass

    def do_GET(self) -> None:
        try:
            self._handle_get()
        except Exception as exc:
            self._log_server_error(exc)
            try:
                self._send_json(500, {"detail": f"Internal server error: {exc}"})
            except Exception:
                pass

    def _handle_get(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path == "/":
            self._send_json(200, {
                "name": "GINI Local Server",
                "runtime": RUNTIME,
                "model": MODEL,
                "status": "running",
            })
        elif path == "/health":
            self._send_json(200, check_runtime_health())
        elif path == "/version":
            self._send_json(200, get_version_info())
        elif path == "/update/check":
            if not _AUTH_LIMITER.allow(self._client_ip()):
                self._send_json(429, {"detail": "Too many update checks. Please wait a minute."}, extra_headers={"Retry-After": "60"})
                return
            qs = urllib.parse.parse_qs(parsed.query)
            platform = (qs.get("platform") or ["all"])[0].strip().lower() or "all"
            cur_ver = (qs.get("current_version") or [""])[0].strip() or None
            force = (qs.get("force") or [""])[0].strip().lower() in ("1", "true", "yes")
            self._send_json(200, check_github_release(platform=platform, current_version=cur_ver, force=force))
        elif path == "/docs/local":
            user, has_tok = self._resolve_auth_user()
            if has_tok and user is None:
                self._send_json(401, {"detail": "Session expired. Please sign in again."})
                return
            if REQUIRE_AUTH and user is None:
                self._send_json(401, {"detail": "Authentication required"})
                return
            self._send_json(200, {"documents": list_local_docs(DOCS_DIR)})
        elif path == "/auth/me":
            user, has_tok = self._resolve_auth_user()
            if not has_tok or user is None:
                self._send_json(401, {"detail": "Not authenticated"})
                return
            self._send_json(200, {"user": user})
        elif path == "/auth/providers":
            self._send_json(200, {"local": True, "google": AUTH.google_configured(), "guest": True})
        elif path == "/auth/google/start":
            if not _AUTH_LIMITER.allow(self._client_ip()):
                self._send_json(429, {"detail": "Too many auth requests. Please wait a minute."}, extra_headers={"Retry-After": "60"})
                return
            qs = urllib.parse.parse_qs(parsed.query)
            mode = "signup" if (qs.get("mode") or [""])[0] == "signup" else "login"
            client_type = "android" if (qs.get("client") or [""])[0] == "android" else "web"
            err_page = "/signup.html" if mode == "signup" else "/login.html"
            cur_user, has_tok = self._resolve_auth_user()
            guest_uid = cur_user["id"] if (has_tok and cur_user and cur_user.get("is_guest")) else ""
            guest_tok = self._session_token() if guest_uid else ""
            try:
                auth_url = AUTH.begin_google_oauth(
                    self._google_redirect_uri(),
                    mode=mode,
                    guest_user_id=guest_uid,
                    guest_token=guest_tok,
                    client_type=client_type,
                )
                self._send_redirect(auth_url)
            except ValueError as exc:
                if "application/json" in (self.headers.get("Accept") or ""):
                    self._send_json(503, {"detail": str(exc)})
                else:
                    msg = urllib.parse.quote(str(exc))
                    self._send_redirect(f"{err_page}?auth_error={msg}")
        elif path == "/auth/google/callback":
            ip = self._client_ip()
            if not _AUTH_LIMITER.allow(ip) or AUTH.check_rate_limit(ip):
                self._send_redirect("/login.html?auth_error=" + urllib.parse.quote("Too many sign-in attempts. Wait a minute."))
                return
            qs = urllib.parse.parse_qs(parsed.query)
            state = (qs.get("state") or [""])[0]
            client_type = AUTH.peek_oauth_client_type(state)
            if "error" in qs:
                mode = AUTH.pop_oauth_mode(state)
                err_page = "/signup.html" if mode == "signup" else "/login.html"
                err_msg = urllib.parse.quote(f"Google sign-in cancelled ({qs['error'][0]}).")
                self._send_redirect(f"{err_page}?auth_error={err_msg}")
                return
            code = (qs.get("code") or [""])[0]
            mode = AUTH.peek_oauth_mode(state)
            err_page = "/signup.html" if mode == "signup" else "/login.html"
            try:
                token, user, guest_uid = AUTH.finish_google_oauth(code, state)
                if guest_uid:
                    STORE.migrate_user_data(guest_uid, user["id"])
                    AUTH.delete_guest_user(guest_uid)
                AUTH.clear_failures(ip)
                if client_type == "android":
                    otc = AUTH.create_mobile_handoff(token, bool(guest_uid))
                    deep_link = f"gini://auth?otc={urllib.parse.quote(otc)}"
                    html_doc = (
                        "<!DOCTYPE html><html><head><meta charset='utf-8'>"
                        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
                        f"<meta http-equiv='refresh' content='0;url={deep_link}'>"
                        "<title>Return to GINI</title>"
                        "<style>body{font-family:sans-serif;background:#fff;color:#0a0a0a;"
                        "display:flex;flex-direction:column;align-items:center;justify-content:center;"
                        "min-height:100vh;margin:0;padding:24px;text-align:center}"
                        "a{display:inline-block;margin-top:16px;padding:12px 24px;border-radius:999px;"
                        "background:#0a0a0a;color:#fff;text-decoration:none;font-weight:600}</style>"
                        "</head><body><h2>Signed in to GINI</h2>"
                        "<p>Returning to the GINI Android app...</p>"
                        f"<a href='{deep_link}'>Open GINI App</a></body></html>"
                    ).encode("utf-8")
                    self.send_response(200)
                    self._send_security_headers()
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", str(len(html_doc)))
                    self.end_headers()
                    self.wfile.write(html_doc)
                    return
                dest = "/?migrated=1" if guest_uid else "/"
                self._send_redirect(dest, set_cookie=self._cookie_header(token))
            except ValueError as exc:
                AUTH.record_failure(ip)
                msg = urllib.parse.quote(str(exc))
                self._send_redirect(f"{err_page}?auth_error={msg}")
        elif path == "/auth/mobile-complete":
            qs = urllib.parse.parse_qs(parsed.query)
            otc = (qs.get("otc") or [""])[0]
            claimed = AUTH.consume_mobile_handoff(otc)
            if not claimed:
                msg = urllib.parse.quote("Sign-in link expired. Please try signing in again.")
                self._send_redirect(f"/login.html?auth_error={msg}")
                return
            token, migrated = claimed
            dest = "/?migrated=1" if migrated else "/"
            self._send_redirect(dest, set_cookie=self._cookie_header(token))
        elif path == "/chats":
            user, has_tok = self._resolve_auth_user()
            if has_tok:
                if user is None:
                    self._send_json(401, {"detail": "Session expired. Please sign in again."})
                    return
                uid = user["id"]
            elif REQUIRE_AUTH:
                self._send_json(401, {"detail": "Authentication required"})
                return
            else:
                qs = urllib.parse.parse_qs(parsed.query)
                uid = ((qs.get("user_id") or [""])[0] or "default").strip() or "default"
            self._send_json(200, {"user_id": uid, "chats": STORE.list_user_chats(uid)})
        elif path.startswith("/memory/"):
            requested_uid = urllib.parse.unquote(path[len("/memory/") :]).strip() or "default"
            user, has_tok = self._resolve_auth_user()
            if has_tok:
                if user is None:
                    self._send_json(401, {"detail": "Session expired. Please sign in again."})
                    return
                if user["id"] != requested_uid:
                    self._send_json(403, {"detail": "Access denied"})
                    return
            elif REQUIRE_AUTH:
                self._send_json(401, {"detail": "Authentication required"})
                return
            self._send_json(200, STORE.list_facts(requested_uid))
        else:
            self._send_json(404, {"detail": "Not found"})

    def do_DELETE(self) -> None:
        try:
            self._handle_delete()
        except Exception as exc:
            self._log_server_error(exc)
            try:
                self._send_json(500, {"detail": f"Internal server error: {exc}"})
            except Exception:
                pass

    def _handle_delete(self) -> None:
        if not self._check_csrf_origin():
            self._send_json(403, {"detail": "Cross-origin request rejected"})
            return
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if path.startswith("/chats/"):
            sid = urllib.parse.unquote(path[len("/chats/") :]).strip()
            user, has_tok = self._resolve_auth_user()
            if has_tok:
                if user is None:
                    self._send_json(401, {"detail": "Session expired. Please sign in again."})
                    return
                uid = user["id"]
            elif REQUIRE_AUTH:
                self._send_json(401, {"detail": "Authentication required"})
                return
            else:
                qs = urllib.parse.parse_qs(parsed.query)
                uid = ((qs.get("user_id") or [""])[0] or "default").strip() or "default"
            deleted = STORE.delete_user_session(uid, sid)
            self._send_json(200, {"deleted": deleted, "session_id": sid, "user_id": uid})
            return
        if path.startswith("/memory/"):
            requested_uid = urllib.parse.unquote(path[len("/memory/") :]).strip() or "default"
            user, has_tok = self._resolve_auth_user()
            if has_tok:
                if user is None:
                    self._send_json(401, {"detail": "Session expired. Please sign in again."})
                    return
                if user["id"] != requested_uid:
                    self._send_json(403, {"detail": "Access denied"})
                    return
            elif REQUIRE_AUTH:
                self._send_json(401, {"detail": "Authentication required"})
                return
            deleted = STORE.delete_user_facts(requested_uid)
            self._send_json(200, {"deleted": deleted, "user_id": requested_uid})
        else:
            self._send_json(404, {"detail": "Not found"})

    def do_POST(self) -> None:
        try:
            self._handle_post()
        except Exception as exc:
            self._log_server_error(exc)
            try:
                self._send_json(500, {"detail": f"Internal server error: {exc}"})
            except Exception:
                pass

    def _handle_post(self) -> None:
        if not self._check_csrf_origin():
            self._send_json(403, {"detail": "Cross-origin request rejected"})
            return
        payload, err_code = self._read_json()
        if payload is None:
            detail = "Request body too large" if err_code == 413 else "Invalid JSON body"
            self._send_json(err_code, {"detail": detail})
            return

        if self.path == "/auth/register":
            ip = self._client_ip()
            if not _AUTH_LIMITER.allow(ip) or AUTH.check_rate_limit(ip):
                self._send_json(429, {"detail": "Too many attempts. Wait a minute."}, extra_headers={"Retry-After": "60"})
                return
            cur_user, has_tok = self._resolve_auth_user()
            guest_uid = cur_user["id"] if (has_tok and cur_user and cur_user.get("is_guest")) else ""
            guest_tok = self._session_token() if guest_uid else ""
            try:
                token, user = AUTH.register_local(
                    str(payload.get("name", "")),
                    str(payload.get("identifier") or payload.get("email") or ""),
                    str(payload.get("password", "")),
                )
                migrated = False
                if guest_uid and guest_uid != user["id"]:
                    STORE.migrate_user_data(guest_uid, user["id"])
                    if guest_tok:
                        AUTH.revoke_token(guest_tok)
                    AUTH.delete_guest_user(guest_uid)
                    migrated = True
                AUTH.clear_failures(ip)
                self._send_json(200, {"user": user, "migrated": migrated}, set_cookie=self._cookie_header(token))
            except ValueError as exc:
                AUTH.record_failure(ip)
                self._send_json(400, {"detail": str(exc)})
            return

        if self.path == "/auth/login":
            ip = self._client_ip()
            if not _AUTH_LIMITER.allow(ip) or AUTH.check_rate_limit(ip):
                self._send_json(429, {"detail": "Too many login attempts. Wait a minute."}, extra_headers={"Retry-After": "60"})
                return
            cur_user, has_tok = self._resolve_auth_user()
            guest_uid = cur_user["id"] if (has_tok and cur_user and cur_user.get("is_guest")) else ""
            guest_tok = self._session_token() if guest_uid else ""
            try:
                token, user = AUTH.login_local(
                    str(payload.get("identifier") or payload.get("email") or ""),
                    str(payload.get("password", "")),
                )
                migrated = False
                if guest_uid and guest_uid != user["id"]:
                    STORE.migrate_user_data(guest_uid, user["id"])
                    if guest_tok:
                        AUTH.revoke_token(guest_tok)
                    AUTH.delete_guest_user(guest_uid)
                    migrated = True
                AUTH.clear_failures(ip)
                self._send_json(200, {"user": user, "migrated": migrated}, set_cookie=self._cookie_header(token))
            except ValueError as exc:
                AUTH.record_failure(ip)
                self._send_json(401, {"detail": str(exc)})
            return

        if self.path == "/auth/guest":
            if not _AUTH_LIMITER.allow(self._client_ip()):
                self._send_json(429, {"detail": "Too many attempts. Wait a minute."}, extra_headers={"Retry-After": "60"})
                return
            try:
                token, user = AUTH.create_guest(str(payload.get("name", "")))
                self._send_json(200, {"user": user}, set_cookie=self._cookie_header(token))
            except ValueError as exc:
                self._send_json(400, {"detail": str(exc)})
            return

        if self.path == "/auth/logout":
            revoked = AUTH.revoke_token(self._session_token())
            self._send_json(200, {"logged_out": revoked}, set_cookie=self._cookie_header("", max_age=0))
            return

        if self.path == "/auth/profile":
            user, has_tok = self._resolve_auth_user()
            if not has_tok or user is None or user.get("is_guest"):
                self._send_json(401, {"detail": "Sign in to update your username."})
                return
            try:
                updated = AUTH.update_username(user["id"], str(payload.get("name", "")))
                self._send_json(200, {"user": updated})
            except ValueError as exc:
                self._send_json(400, {"detail": str(exc)})
            return

        if self.path == "/chat/cancel":
            auth_user, has_tok = self._resolve_auth_user()
            if has_tok and auth_user is None:
                self._send_json(401, {"detail": "Session expired. Please sign in again."})
                return
            if REQUIRE_AUTH and auth_user is None:
                self._send_json(401, {"detail": "Authentication required"})
                return
            req_id = str(payload.get("request_id", ""))
            self._send_json(200, {"cancelled": cancel_stream(req_id), "request_id": req_id})
            return

        if self.path not in ("/chat", "/chat/stream"):
            self._send_json(404, {"detail": "Not found"})
            return

        auth_user, has_tok = self._resolve_auth_user()
        if has_tok and auth_user is None:
            self._send_json(401, {"detail": "Session expired. Please sign in again."})
            return
        if REQUIRE_AUTH and auth_user is None:
            self._send_json(401, {"detail": "Authentication required"})
            return

        rate_key = auth_user["id"] if auth_user else self._client_ip()
        if not _CHAT_LIMITER.allow(rate_key):
            self._send_json(
                429,
                {"detail": "Rate limit exceeded. Please wait a few seconds before sending more messages."},
                extra_headers={"Retry-After": "60"},
            )
            return

        try:
            latest_msg = extract_user_message(payload)
        except ValueError as exc:
            self._send_json(400, {"detail": str(exc)})
            return

        user_id = auth_user["id"] if auth_user else (str(payload.get("user_id") or "default").strip() or "default")
        acct_name = (auth_user.get("name") or "") if auth_user else ""
        STORE.learn_from_message(user_id, latest_msg, account_name=acct_name)
        req_sid = payload.get("session_id")
        sid = STORE.get_or_create_session(user_id, str(req_sid) if req_sid else None)
        STORE.add_turn(sid, "user", latest_msg)

        instant = try_instant_reply(latest_msg, user_id)

        if self.path == "/chat":
            t0 = time.perf_counter()
            if instant is not None:
                text, source = instant
                STORE.add_turn(sid, "assistant", text)
                self._send_json(200, {
                    "response": text,
                    "source": source,
                    "model": None,
                    "session_id": sid,
                    "user_id": user_id,
                    "latency_ms": int((time.perf_counter() - t0) * 1000),
                })
                return

            messages, docs_used = build_context(payload, user_id, sid, latest_msg)
            try:
                text, active_model = generate_once(messages)
                STORE.add_turn(sid, "assistant", text)
                self._send_json(200, {
                    "response": text,
                    "source": RUNTIME + ("+local-docs" if docs_used else ""),
                    "model": active_model,
                    "session_id": sid,
                    "user_id": user_id,
                    "latency_ms": int((time.perf_counter() - t0) * 1000),
                })
            except RuntimeError as exc:
                self._send_json(503, {"detail": str(exc)})
            return

        # /chat/stream (SSE)
        t0 = time.perf_counter()
        request_id = str(payload.get("request_id") or uuid.uuid4().hex)
        cancel_ev = register_stream(request_id)

        self.send_response(200)
        self._send_cors()
        self._send_security_headers()
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()

        try:
            self._sse("start", {"request_id": request_id, "user_id": user_id})

            if instant is not None:
                text, source = instant
                self._sse("meta", {"source": source, "model": None})
                self._sse("token", {"t": text})
                STORE.add_turn(sid, "assistant", text)
                self._sse("done", {
                    "latency_ms": int((time.perf_counter() - t0) * 1000),
                    "session_id": sid,
                    "cancelled": False,
                })
                return

            messages, docs_used = build_context(payload, user_id, sid, latest_msg)
            parts: List[str] = []
            for ev_name, ev_data in stream_tokens(messages, cancel_ev, docs_used):
                if ev_name == "token":
                    parts.append(ev_data.get("t", ""))
                self._sse(ev_name, ev_data)

            full_text = "".join(parts).strip()
            if full_text and not cancel_ev.is_set():
                STORE.add_turn(sid, "assistant", full_text)

            self._sse("done", {
                "latency_ms": int((time.perf_counter() - t0) * 1000),
                "session_id": sid,
                "cancelled": cancel_ev.is_set(),
            })
        except RuntimeError as exc:
            self._sse("error", {"detail": str(exc)})
        except BrokenPipeError:
            pass
        finally:
            unregister_stream(request_id)

    def log_message(self, format, *args) -> None:
        print(f"[gini-llm] {format % args}")


def main() -> None:
    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer((HOST, PORT), GiniServerHandler)
    print(f"GINI Local Server listening on http://{HOST}:{PORT} (runtime={RUNTIME}, model={MODEL})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping GINI Local Server.")
    finally:
        server.server_close()
        STORE.close()
        AUTH.close()


if __name__ == "__main__":
    main()
