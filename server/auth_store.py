"""Google OAuth 2.0 PKCE authentication store for GINI (Python stdlib only).

Features:
  - Google OAuth 2.0 Authorization Code Flow with PKCE (S256)
  - Opaque revocable server session tokens (for HttpOnly cookies)
  - Per-IP auth failure lockout & SQLite WAL persistence
"""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, Optional, Tuple

_SESSION_TTL_DAYS = 30
_MAX_FAILS = 15
_LOCKOUT_WINDOW_S = 300


def _b64u_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def normalize_email(raw: str) -> str:
    return (raw or "").strip().lower()


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 200_000)
    return f"pbkdf2_sha256${_b64u_encode(salt)}${_b64u_encode(dk)}"


def _verify_password(password: str, stored: str) -> bool:
    try:
        alg, salt_b64, hash_b64 = (stored or "").split("$", 2)
        if alg != "pbkdf2_sha256":
            return False
        salt = base64.urlsafe_b64decode(salt_b64 + "=" * (-len(salt_b64) % 4))
        expected = base64.urlsafe_b64decode(hash_b64 + "=" * (-len(hash_b64) % 4))
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 200_000)
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def _parse_identifier(raw: str) -> Tuple[Optional[str], Optional[str]]:
    """Return (email, username) tuple validated from email or handle input."""
    ident = (raw or "").strip()
    if "@" in ident:
        email = normalize_email(ident)
        if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email) or len(email) > 120:
            raise ValueError("Please enter a valid email address or username.")
        return email, None
    uname = ident.lower()
    if not re.match(r"^[a-z0-9._-]{3,32}$", uname):
        raise ValueError("Username must be 3 to 32 characters (letters, numbers, ., _, -) or a valid email.")
    return None, uname


class AuthStore:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._failures: Dict[str, list] = {}
        self._oauth_states: Dict[str, dict] = {}
        self._mobile_handoffs: Dict[str, dict] = {}
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY,
                    email TEXT UNIQUE,
                    phone TEXT UNIQUE,
                    name TEXT NOT NULL DEFAULT '',
                    password_hash TEXT NOT NULL DEFAULT '',
                    is_guest INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS auth_sessions (
                    token_hash TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    is_guest INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL
                );
                """
            )
            cols = {r["name"] for r in self._conn.execute("PRAGMA table_info(users)").fetchall()}
            if "google_sub" not in cols:
                self._conn.execute("ALTER TABLE users ADD COLUMN google_sub TEXT")
            if "auth_provider" not in cols:
                self._conn.execute("ALTER TABLE users ADD COLUMN auth_provider TEXT NOT NULL DEFAULT 'google'")
            if "username_set" not in cols:
                self._conn.execute("ALTER TABLE users ADD COLUMN username_set INTEGER NOT NULL DEFAULT 1")
            if "username" not in cols:
                self._conn.execute("ALTER TABLE users ADD COLUMN username TEXT")
            self._conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_google_sub ON users(google_sub)"
            )
            self._conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_username ON users(username)"
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ── Rate limiting ────────────────────────────────────────────────────────
    def check_rate_limit(self, client_ip: str) -> bool:
        now = time.time()
        with self._lock:
            attempts = [t for t in self._failures.get(client_ip, []) if now - t < _LOCKOUT_WINDOW_S]
            self._failures[client_ip] = attempts
            return len(attempts) >= _MAX_FAILS

    def record_failure(self, client_ip: str) -> None:
        now = time.time()
        with self._lock:
            attempts = [t for t in self._failures.get(client_ip, []) if now - t < _LOCKOUT_WINDOW_S]
            attempts.append(now)
            self._failures[client_ip] = attempts

    def clear_failures(self, client_ip: str) -> None:
        with self._lock:
            self._failures.pop(client_ip, None)

    # ── Google OAuth 2.0 (Authorization Code Flow + PKCE) ───────────────────
    def google_configured(self) -> bool:
        cid = os.environ.get("GINI_GOOGLE_CLIENT_ID", "").strip()
        csec = os.environ.get("GINI_GOOGLE_CLIENT_SECRET", "").strip()
        return bool(cid and csec)

    def begin_google_oauth(
        self,
        redirect_uri: str,
        mode: str = "login",
        guest_user_id: str = "",
        guest_token: str = "",
        client_type: str = "web",
    ) -> str:
        client_id = os.environ.get("GINI_GOOGLE_CLIENT_ID", "").strip()
        client_secret = os.environ.get("GINI_GOOGLE_CLIENT_SECRET", "").strip()
        if not client_id or not client_secret:
            raise ValueError(
                "Google Sign-In is not configured on this server yet. "
                "Add Google OAuth credentials in Setup (or connect to a hosted GINI server), or continue as Guest."
            )
        state = secrets.token_urlsafe(24)
        verifier = secrets.token_urlsafe(48)
        challenge = _b64u_encode(hashlib.sha256(verifier.encode("ascii")).digest())
        clean_mode = "signup" if mode == "signup" else "login"
        clean_client = "android" if client_type == "android" else "web"
        now = time.time()
        with self._lock:
            expired = [k for k, v in self._oauth_states.items() if v["expires_at"] <= now]
            for k in expired:
                self._oauth_states.pop(k, None)
            self._oauth_states[state] = {
                "verifier": verifier,
                "redirect_uri": redirect_uri,
                "mode": clean_mode,
                "client_type": clean_client,
                "guest_user_id": guest_user_id or "",
                "guest_token": guest_token or "",
                "expires_at": now + 300,
            }

        params = urllib.parse.urlencode({
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "openid email profile",
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "prompt": "select_account",
        })
        return f"https://accounts.google.com/o/oauth2/v2/auth?{params}"

    def pop_oauth_mode(self, state: str) -> str:
        with self._lock:
            entry = self._oauth_states.pop(state, None)
        return entry.get("mode", "login") if entry else "login"

    def peek_oauth_mode(self, state: str) -> str:
        with self._lock:
            entry = self._oauth_states.get(state)
        return entry.get("mode", "login") if entry else "login"

    def peek_oauth_client_type(self, state: str) -> str:
        with self._lock:
            entry = self._oauth_states.get(state)
        return entry.get("client_type", "web") if entry else "web"

    def create_mobile_handoff(self, session_token: str, migrated: bool = False) -> str:
        code = secrets.token_urlsafe(24)
        now = time.time()
        with self._lock:
            expired = [k for k, v in self._mobile_handoffs.items() if v["expires_at"] <= now]
            for k in expired:
                self._mobile_handoffs.pop(k, None)
            self._mobile_handoffs[code] = {
                "token": session_token,
                "migrated": bool(migrated),
                "expires_at": now + 90,
            }
        return code

    def consume_mobile_handoff(self, code: str) -> Optional[Tuple[str, bool]]:
        if not code:
            return None
        now = time.time()
        with self._lock:
            entry = self._mobile_handoffs.pop(code.strip(), None)
        if not entry or entry["expires_at"] <= now:
            return None
        return entry["token"], bool(entry.get("migrated"))

    # ── Built-in Email / Username + Password Accounts ────────────────────────
    def register_local(self, name: str, identifier: str, password: str) -> Tuple[str, dict]:
        email, uname = _parse_identifier(identifier)
        clean_name = re.sub(r"\s+", " ", (name or "").strip())
        if not clean_name:
            clean_name = email.split("@")[0] if email else (uname or "User")
        if len(clean_name) < 2 or len(clean_name) > 40:
            raise ValueError("Display name must be between 2 and 40 characters.")
        if not password or len(password) < 6 or len(password) > 128:
            raise ValueError("Password must be between 6 and 128 characters.")

        pw_hash = _hash_password(password)
        user_id = "usr_" + secrets.token_hex(8)
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            if email:
                exists = self._conn.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
                if exists:
                    raise ValueError("An account with that email already exists. Please log in instead.")
            if uname:
                exists = self._conn.execute("SELECT id FROM users WHERE username = ?", (uname,)).fetchone()
                if exists:
                    raise ValueError("That username is already taken. Try another or log in.")
            self._conn.execute(
                """
                INSERT INTO users (id, email, phone, name, password_hash, is_guest, created_at, google_sub, auth_provider, username_set, username)
                VALUES (?, ?, NULL, ?, ?, 0, ?, NULL, 'local', 1, ?)
                """,
                (user_id, email, clean_name, pw_hash, now, uname),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        token = self._issue_session(user_id, is_guest=False)
        return token, self._row_to_user(row)

    def login_local(self, identifier: str, password: str) -> Tuple[str, dict]:
        ident = (identifier or "").strip()
        if not ident or not password:
            raise ValueError("Enter your email or username and password.")
        norm = ident.lower()
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM users WHERE is_guest = 0 AND (email = ? OR username = ?)",
                (norm, norm),
            ).fetchone()
        if not row or not row["password_hash"]:
            _verify_password(password, _hash_password("dummy_timing_pad"))
            if row and row["auth_provider"] == "google" and not row["password_hash"]:
                raise ValueError("This account uses Google Sign-In. Click Continue with Google above.")
            raise ValueError("Invalid email/username or password.")
        if not _verify_password(password, row["password_hash"]):
            raise ValueError("Invalid email/username or password.")
        user = self._row_to_user(row)
        token = self._issue_session(user["id"], is_guest=False)
        return token, user

    def finish_google_oauth(self, code: str, state: str) -> Tuple[str, dict, str]:
        client_id = os.environ.get("GINI_GOOGLE_CLIENT_ID", "").strip()
        client_secret = os.environ.get("GINI_GOOGLE_CLIENT_SECRET", "").strip()
        if not client_id or not client_secret:
            raise ValueError("Google Sign-In is not configured.")

        with self._lock:
            entry = self._oauth_states.pop(state, None)
        if not entry or entry["expires_at"] <= time.time():
            raise ValueError("Google login session expired. Please try again.")

        token_payload = {
            "client_id": client_id,
            "client_secret": client_secret,
            "code": code,
            "code_verifier": entry["verifier"],
            "redirect_uri": entry["redirect_uri"],
            "grant_type": "authorization_code",
        }

        req = urllib.request.Request(
            "https://oauth2.googleapis.com/token",
            data=urllib.parse.urlencode(token_payload).encode("utf-8"),
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=12) as resp:
                tok_data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")[:300]
            raise ValueError(f"Google token exchange failed ({exc.code}): {err_body}") from exc
        except Exception as exc:
            raise ValueError(f"Google token exchange failed: {exc}") from exc

        access_token = tok_data.get("access_token")
        if not access_token:
            raise ValueError("Google did not return an access token.")

        info_req = urllib.request.Request(
            "https://openidconnect.googleapis.com/v1/userinfo",
            headers={"Authorization": f"Bearer {access_token}"},
            method="GET",
        )
        try:
            with urllib.request.urlopen(info_req, timeout=10) as resp:
                profile = json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            raise ValueError(f"Could not read Google profile: {exc}") from exc

        sub = str(profile.get("sub") or "").strip()
        email = normalize_email(str(profile.get("email") or ""))
        name = str(profile.get("name") or "").strip()[:60]
        if not sub:
            raise ValueError("Google account profile is missing user ID.")

        with self._lock:
            row = self._conn.execute("SELECT * FROM users WHERE google_sub = ?", (sub,)).fetchone()
            if not row and email:
                row = self._conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
                if row:
                    self._conn.execute(
                        "UPDATE users SET google_sub = ?, auth_provider = 'google', username_set = 1, "
                        "name = COALESCE(NULLIF(?, ''), NULLIF(name, ''), ?) WHERE id = ?",
                        (sub, name, email.split("@")[0], row["id"]),
                    )
                    self._conn.commit()
                    row = self._conn.execute("SELECT * FROM users WHERE id = ?", (row["id"],)).fetchone()
            if not row:
                user_id = "usr_" + secrets.token_hex(8)
                display_name = name or (email.split("@")[0] if email else "Google User")
                now = datetime.now(timezone.utc).isoformat()
                self._conn.execute(
                    """
                    INSERT INTO users (id, email, phone, name, password_hash, is_guest, created_at, google_sub, auth_provider, username_set)
                    VALUES (?, ?, NULL, ?, '', 0, ?, ?, 'google', 1)
                    """,
                    (user_id, email or None, display_name, now, sub),
                )
                self._conn.commit()
                row = self._conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            elif row["auth_provider"] != "google" or not row["username_set"] or (name and not row["name"]):
                display_name = name or row["name"] or (email.split("@")[0] if email else "Google User")
                self._conn.execute(
                    "UPDATE users SET auth_provider = 'google', username_set = 1, name = ? WHERE id = ?",
                    (display_name, row["id"]),
                )
                self._conn.commit()
                row = self._conn.execute("SELECT * FROM users WHERE id = ?", (row["id"],)).fetchone()
            user = self._row_to_user(row)

        guest_uid = str(entry.get("guest_user_id") or "").strip()
        guest_tok = str(entry.get("guest_token") or "").strip()
        if guest_tok:
            self.revoke_token(guest_tok)

        session_token = self._issue_session(user["id"], is_guest=False)
        return session_token, user, (guest_uid if guest_uid and guest_uid != user["id"] else "")

    def update_username(self, user_id: str, username: str) -> dict:
        clean = re.sub(r"\s+", " ", (username or "").strip())
        if len(clean) < 2 or len(clean) > 40:
            raise ValueError("Username must be between 2 and 40 characters.")
        with self._lock:
            cur = self._conn.execute(
                "UPDATE users SET name = ?, username_set = 1 WHERE id = ?",
                (clean, user_id),
            )
            self._conn.commit()
            if cur.rowcount == 0:
                raise ValueError("Account not found.")
            row = self._conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return self._row_to_user(row)

    # ── Guest Accounts & Opaque HttpOnly Sessions ────────────────────────────
    def create_guest(self, name: str) -> Tuple[str, dict]:
        clean = re.sub(r"\s+", " ", (name or "").strip())
        if len(clean) < 2 or len(clean) > 40:
            raise ValueError("Please enter your name (2 to 40 characters).")
        guest_id = "guest_" + secrets.token_hex(8)
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO users (id, email, phone, name, password_hash, is_guest, created_at, google_sub, auth_provider, username_set)
                VALUES (?, NULL, NULL, ?, '', 1, ?, NULL, 'guest', 1)
                """,
                (guest_id, clean, now),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM users WHERE id = ?", (guest_id,)).fetchone()
        token = self._issue_session(guest_id, is_guest=True)
        return token, self._row_to_user(row)

    def delete_guest_user(self, guest_user_id: str) -> None:
        if not guest_user_id or not guest_user_id.startswith("guest_"):
            return
        with self._lock:
            self._conn.execute("DELETE FROM auth_sessions WHERE user_id = ?", (guest_user_id,))
            self._conn.execute("DELETE FROM users WHERE id = ? AND is_guest = 1", (guest_user_id,))
            self._conn.commit()

    def _issue_session(self, user_id: str, is_guest: bool = False) -> str:
        token = secrets.token_urlsafe(32)
        now = datetime.now(timezone.utc)
        expires = now + timedelta(days=_SESSION_TTL_DAYS)
        with self._lock:
            self._conn.execute("DELETE FROM auth_sessions WHERE expires_at <= ?", (now.isoformat(),))
            self._conn.execute(
                """
                INSERT INTO auth_sessions (token_hash, user_id, is_guest, created_at, expires_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (_hash_token(token), user_id, 1 if is_guest else 0, now.isoformat(), expires.isoformat()),
            )
            self._conn.commit()
        return token

    def verify_token(self, token: str) -> Optional[dict]:
        if not token:
            return None
        th = _hash_token(token.strip())
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._lock:
            sess = self._conn.execute(
                "SELECT user_id, is_guest, expires_at FROM auth_sessions WHERE token_hash = ?",
                (th,),
            ).fetchone()
            if not sess:
                return None
            if sess["expires_at"] <= now_iso:
                self._conn.execute("DELETE FROM auth_sessions WHERE token_hash = ?", (th,))
                self._conn.commit()
                return None
            row = self._conn.execute(
                "SELECT * FROM users WHERE id = ?", (sess["user_id"],)
            ).fetchone()
            if not row:
                return None
            return self._row_to_user(row)

    def revoke_token(self, token: str) -> bool:
        if not token:
            return False
        th = _hash_token(token.strip())
        with self._lock:
            cur = self._conn.execute("DELETE FROM auth_sessions WHERE token_hash = ?", (th,))
            self._conn.commit()
            return cur.rowcount > 0

    @staticmethod
    def _row_to_user(row: sqlite3.Row) -> dict:
        keys = row.keys()
        is_guest = bool(row["is_guest"]) if "is_guest" in keys else False
        provider = row["auth_provider"] if "auth_provider" in keys else ("guest" if is_guest else "google")
        uname_set = bool(row["username_set"]) if "username_set" in keys else bool(row["name"])
        fallback = "Guest" if is_guest else (row["email"].split("@")[0] if row["email"] else "User")
        return {
            "id": row["id"],
            "email": row["email"],
            "name": row["name"] or fallback,
            "is_guest": is_guest,
            "auth_provider": provider,
            "username_set": uname_set,
            "needs_username": (provider not in ("google", "guest")) and (not uname_set),
        }
