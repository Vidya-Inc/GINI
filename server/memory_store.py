"""Per-user persistent SQLite + dedicated per-user JSON memory storage (Python stdlib only)."""
import json
import os
import re
import shutil
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple


_SKIP_ROLE_WORDS = {
    "fine", "good", "okay", "ok", "great", "sorry", "tired", "busy", "here", "ready",
    "done", "sure", "stuck", "confused", "curious", "back", "testing", "trying",
    "looking", "asking", "wondering", "not", "just", "only", "very", "so",
}
_SECRET_WORDS_RE = re.compile(r"\b(?:password|passcode|otp|pin|secret|api[_\s-]?key|token)\b", re.I)
_GREETING_ONLY_RE = re.compile(
    r"^(?:hi+|hello+|hey+|hii+|namaste|thanks|thank you|thx|ok+|okay|bye+|good morning|good evening)\W*$",
    re.I,
)


def _safe_user_folder(user_id: str) -> str:
    clean = re.sub(r"[^a-zA-Z0-9._-]", "_", (user_id or "").strip())
    return clean[:80] or "default"


class MemoryStore:
    def __init__(self, db_path: Path, users_dir: Optional[Path] = None):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.users_dir = Path(users_dir) if users_dir else (self.db_path.parent / "users")
        self.users_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS turns (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS facts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    category TEXT NOT NULL,
                    topic TEXT NOT NULL,
                    value TEXT NOT NULL,
                    added_at TEXT NOT NULL,
                    UNIQUE(user_id, category, topic)
                );
                """
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def get_or_create_session(self, user_id: str, session_id: Optional[str]) -> str:
        with self._lock:
            if session_id:
                row = self._conn.execute(
                    "SELECT id, user_id FROM sessions WHERE id = ?",
                    (session_id,),
                ).fetchone()
                if row and row["user_id"] == user_id:
                    return str(row["id"])
                sid = uuid.uuid4().hex if row else session_id
            else:
                sid = uuid.uuid4().hex
            now = datetime.now(timezone.utc).isoformat()
            self._conn.execute(
                "INSERT INTO sessions (id, user_id, created_at) VALUES (?, ?, ?)",
                (sid, user_id, now),
            )
            self._conn.commit()
            return sid

    def list_user_chats(self, user_id: str, limit: int = 40) -> List[dict]:
        with self._lock:
            sess_rows = self._conn.execute(
                """
                SELECT s.id, s.created_at,
                       COALESCE(MAX(t.created_at), s.created_at) AS updated_at
                FROM sessions s
                LEFT JOIN turns t ON t.session_id = s.id
                WHERE s.user_id = ?
                GROUP BY s.id
                ORDER BY updated_at DESC
                LIMIT ?
                """,
                (user_id, limit),
            ).fetchall()
            chats: List[dict] = []
            for s in sess_rows:
                turn_rows = self._conn.execute(
                    "SELECT id, role, content FROM turns WHERE session_id = ? ORDER BY id ASC",
                    (s["id"],),
                ).fetchall()
                if not turn_rows:
                    continue
                first_user = next((r["content"] for r in turn_rows if r["role"] == "user"), "")
                title = (
                    (first_user[:42] + "…") if len(first_user) > 42 else first_user
                ) or "New chat"
                chats.append({
                    "id": str(s["id"]),
                    "session_id": str(s["id"]),
                    "title": title,
                    "updated_at": str(s["updated_at"]),
                    "messages": [
                        {
                            "id": f"srv_{t['id']}",
                            "role": str(t["role"]),
                            "content": str(t["content"]),
                        }
                        for t in turn_rows
                    ],
                })
        return chats

    def delete_user_session(self, user_id: str, session_id: str) -> bool:
        """Delete a chat transcript after preserving any durable user facts in GINI's user storage."""
        with self._lock:
            row = self._conn.execute(
                "SELECT id FROM sessions WHERE id = ? AND user_id = ?",
                (session_id, user_id),
            ).fetchone()
            if not row:
                return False
            user_turns = self._conn.execute(
                "SELECT content FROM turns WHERE session_id = ? AND role = 'user' ORDER BY id ASC",
                (session_id,),
            ).fetchall()

        # Consolidate durable details from the chat before removing transcript rows
        for t in user_turns:
            self.learn_from_message(user_id, str(t["content"] or ""))

        with self._lock:
            self._conn.execute("DELETE FROM turns WHERE session_id = ?", (session_id,))
            self._conn.execute(
                "DELETE FROM sessions WHERE id = ? AND user_id = ?",
                (session_id, user_id),
            )
            self._conn.commit()
            return True

    def add_turn(self, session_id: str, role: str, content: str) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            self._conn.execute(
                "INSERT INTO turns (session_id, role, content, created_at) VALUES (?, ?, ?, ?)",
                (session_id, role, content, now),
            )
            self._conn.commit()

    def get_history(self, session_id: str, limit: int = 20) -> List[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT role, content FROM turns WHERE session_id = ? ORDER BY id DESC LIMIT ?",
                (session_id, limit),
            ).fetchall()
        return [{"role": r["role"], "content": r["content"]} for r in reversed(rows)]

    def _user_vault_path(self, user_id: str) -> Path:
        folder = self.users_dir / _safe_user_folder(user_id)
        folder.mkdir(parents=True, exist_ok=True)
        return folder / "memory.json"

    def _read_vault_unlocked(self, user_id: str) -> dict:
        p = self._user_vault_path(user_id)
        if p.is_file():
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
            except Exception:
                pass
        return {
            "user_id": user_id,
            "profile": {},
            "facts": [],
            "recent_topics": [],
            "updated_at": "",
        }

    def _sync_vault_unlocked(
        self, user_id: str, recent_topic: Optional[str] = None, clear_topics: bool = False
    ) -> None:
        vault = self._read_vault_unlocked(user_id)
        rows = self._conn.execute(
            "SELECT category, topic, value, added_at FROM facts WHERE user_id = ? ORDER BY id DESC",
            (user_id,),
        ).fetchall()
        facts = [dict(r) for r in rows]

        profile: Dict[str, object] = {}
        for f in reversed(facts):
            cat = f["category"]
            top = f["topic"]
            val = f["value"]
            if top == "name":
                profile["name"] = val
            elif top == "location":
                profile["location"] = val
            elif top in ("role", "study", "workplace"):
                profile[top] = val
            elif top == "preferred_language":
                profile["preferred_language"] = val
            elif cat == "project":
                profile.setdefault("projects", [])
                if val not in profile["projects"]:
                    profile["projects"].append(val)
            elif cat == "preference":
                profile.setdefault("preferences", [])
                if val not in profile["preferences"]:
                    profile["preferences"].append(val)

        topics = [] if clear_topics else list(vault.get("recent_topics") or [])
        if recent_topic:
            cleaned = recent_topic.strip()
            topics = [t for t in topics if t.get("summary", "").lower() != cleaned.lower()]
            topics.insert(0, {
                "summary": cleaned,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            })
            topics = topics[:8]

        payload = {
            "user_id": user_id,
            "profile": profile,
            "facts": facts,
            "recent_topics": topics,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        p = self._user_vault_path(user_id)
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, p)

    def _upsert_fact_unlocked(self, user_id: str, value: str, topic: str, category: str) -> dict:
        clean_val = value.strip()
        now = datetime.now(timezone.utc).isoformat()
        self._conn.execute(
            """
            INSERT INTO facts (user_id, category, topic, value, added_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(user_id, category, topic)
            DO UPDATE SET value = excluded.value, added_at = excluded.added_at
            """,
            (user_id, category, topic, clean_val, now),
        )
        return {"category": category, "topic": topic, "value": clean_val, "added_at": now}

    def save_fact(
        self, user_id: str, value: str, topic: Optional[str] = None, category: str = "personal"
    ) -> dict:
        clean_val = value.strip()
        derived_topic = topic or self._derive_topic(clean_val)
        with self._lock:
            rec = self._upsert_fact_unlocked(user_id, clean_val, derived_topic, category)
            self._conn.commit()
            self._sync_vault_unlocked(user_id)
        return rec

    def get_user_vault(self, user_id: str) -> dict:
        with self._lock:
            vault = self._read_vault_unlocked(user_id)
            if not vault.get("facts") and not self._user_vault_path(user_id).is_file():
                self._sync_vault_unlocked(user_id)
                vault = self._read_vault_unlocked(user_id)
            return vault

    def learn_from_message(
        self, user_id: str, text: str, account_name: str = ""
    ) -> List[dict]:
        """Automatically extract durable user info, preferences & ongoing context from chat."""
        stripped = (text or "").strip()
        saved: List[dict] = []
        clean_acct = (account_name or "").strip()

        with self._lock:
            changed = False
            if clean_acct and clean_acct.lower() != "guest":
                existing_name = self._conn.execute(
                    "SELECT value FROM facts WHERE user_id = ? AND category = 'personal' AND topic = 'name'",
                    (user_id,),
                ).fetchone()
                if not existing_name:
                    saved.append(self._upsert_fact_unlocked(user_id, clean_acct, "name", "personal"))
                    changed = True

            if not stripped or _SECRET_WORDS_RE.search(stripped) or re.fullmatch(r"\d{4,8}", stripped):
                if changed:
                    self._conn.commit()
                    self._sync_vault_unlocked(user_id)
                return saved

            for category, topic, value in self._extract_durable_facts(stripped):
                saved.append(self._upsert_fact_unlocked(user_id, value, topic, category))
                changed = True

            low = stripped.lower().rstrip(".?! ").strip()
            is_mem_query = bool(
                re.search(r"\b(what|kya)\b", low) and re.search(r"\b(remember|yaad)\b", low)
            )
            recent_topic = None
            if (
                len(stripped) >= 14
                and not _GREETING_ONLY_RE.match(stripped)
                and not is_mem_query
            ):
                recent_topic = stripped[:160].rstrip()

            if changed or recent_topic:
                self._conn.commit()
                self._sync_vault_unlocked(user_id, recent_topic=recent_topic)

        return saved

    @staticmethod
    def _extract_durable_facts(text: str) -> List[Tuple[str, str, str]]:
        """Extract clean (category, topic, value) tuples from natural user sentences."""
        found: List[Tuple[str, str, str]] = []
        raw_parts = re.split(r"[.!?\n;]+", text)
        clauses: List[str] = []
        for part in raw_parts:
            subparts = re.split(
                r"\s*,\s*|\s+\band\b\s+(?=(?:i\b|i'm\b|my\b|call\b|reply\b|respond\b|always\b|please\b))",
                part.strip(),
                flags=re.I,
            )
            clauses.extend(s.strip() for s in subparts if s.strip())

        is_question_whole = "?" in text
        for clause in clauses:
            # Name / nickname
            m = (
                re.search(r"\bmy name is\s+([A-Za-z][A-Za-z .'-]{1,38})$", clause, re.I)
                or re.search(r"\bcall me\s+([A-Za-z][A-Za-z .'-]{1,35})$", clause, re.I)
                or re.search(r"\bmera naam\s+([A-Za-z][A-Za-z .'-]{1,35})\s+hai\b", clause, re.I)
                or re.search(r"\bmujhe\s+([A-Za-z][A-Za-z .'-]{1,35})\s+(?:bulao|bolna|kehna)\b", clause, re.I)
            )
            if m and not is_question_whole:
                name = m.group(1).strip(" ,.")
                if name and len(name.split()) <= 4:
                    found.append(("personal", "name", name))

            # Location / city
            m = (
                re.search(
                    r"\b(?:i live in|i'm from|i am from|i stay in|based in)\s+([A-Za-z0-9 ,'-]{2,45})$",
                    clause,
                    re.I,
                )
                or re.search(
                    r"\bmain\s+([A-Za-z0-9 ,'-]{2,40})\s+(?:mein rehta|mein rehti|se)\s+hoon\b",
                    clause,
                    re.I,
                )
            )
            if m and not is_question_whole:
                loc = m.group(1).strip(" ,.")
                if loc:
                    found.append(("personal", "location", loc))

            # Role / profession / study
            m = re.search(
                r"\b(?:i am|i'm)\s+(?:a|an)\s+([A-Za-z0-9][A-Za-z0-9 &/'-]{2,55})$",
                clause,
                re.I,
            )
            if m and not is_question_whole:
                role = m.group(1).strip(" ,.")
                if role and role.split()[0].lower() not in _SKIP_ROLE_WORDS:
                    found.append(("work", "role", role))

            m = re.search(r"\bi work (?:as|at)\s+([A-Za-z0-9 &.,'-]{2,60})$", clause, re.I)
            if m and not is_question_whole:
                found.append(("work", "workplace", m.group(1).strip(" ,.")))

            m = re.search(r"\b(?:i study|i am studying|i'm studying)\s+([A-Za-z0-9 &.,'-]{2,60})$", clause, re.I)
            if m and not is_question_whole:
                found.append(("work", "study", m.group(1).strip(" ,.")))

            # Projects / goals
            m = (
                re.search(
                    r"\b(?:i am working on|i'm working on|i am building|i'm building|my project is|my goal is|i'm preparing for|i am preparing for)\s+(.{3,90})$",
                    clause,
                    re.I,
                )
                or re.search(r"\b(?:i want to build|i want to learn|i want to crack)\s+(.{3,90})$", clause, re.I)
            )
            if m and not is_question_whole:
                proj = m.group(1).strip(" ,.")
                if proj:
                    low_c = clause.lower()
                    topic = (
                        "goal"
                        if ("goal" in low_c or "preparing" in low_c or "want to" in low_c)
                        else "current_project"
                    )
                    found.append(("project", topic, proj))

            # Language & response preferences
            if re.search(r"\b(?:reply|respond|talk|chat|speak)\s+(?:to me\s+)?in\s+hinglish\b|\bhinglish mein\b", clause, re.I):
                found.append(("preference", "preferred_language", "Hinglish"))
            elif re.search(r"\b(?:reply|respond|talk|chat|speak)\s+(?:to me\s+)?in\s+hindi\b|\bhindi mein\b", clause, re.I):
                found.append(("preference", "preferred_language", "Hindi"))
            elif re.search(r"\b(?:reply|respond|talk|chat|speak)\s+(?:to me\s+)?in\s+english\b", clause, re.I):
                found.append(("preference", "preferred_language", "English"))

            m = re.search(r"\bmy favorite\s+([A-Za-z0-9 _-]{2,25})\s+(?:is|are)\s+(.{2,60})$", clause, re.I)
            if m and not is_question_whole:
                sub = re.sub(r"\s+", "_", m.group(1).strip().lower())
                found.append(("preference", f"favorite_{sub}", m.group(2).strip(" ,.")))

            m = re.search(r"\b(?:i prefer|always give me|please keep answers)\s+(.{3,80})$", clause, re.I)
            if m and not is_question_whole:
                pref = m.group(1).strip(" ,.")
                found.append(("preference", MemoryStore._derive_topic(pref), pref))

        return found

    def build_user_memory_context(self, user_id: str, query: str = "", limit: int = 8) -> str:
        """Build prompt context from user's persistent facts + recent continuity topics."""
        facts = self.recall_facts(user_id, query=query, limit=limit)
        vault = self.get_user_vault(user_id)
        topics = vault.get("recent_topics") or []

        lines: List[str] = []
        if facts:
            lines.append("Remembered details about this user (persisted across all chats):")
            lines.extend(f"- [{f['category']}] {f['topic']}: {f['value']}" for f in facts)
        if topics:
            lines.append("Recent ongoing topics/focus from this user's continuous GINI memory:")
            lines.extend(f"- {t['summary']}" for t in topics[:4] if t.get("summary"))
        return "\n".join(lines)

    def list_facts(self, user_id: str) -> List[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT topic, value, category, added_at FROM facts WHERE user_id = ? ORDER BY id DESC",
                (user_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def recall_facts(self, user_id: str, query: str = "", limit: int = 5) -> List[dict]:
        facts = self.list_facts(user_id)
        if not query.strip():
            return facts[:limit]
        q_tokens = set(re.findall(r"[a-z0-9]{2,}", query.lower()))
        if not q_tokens:
            return facts[:limit]
        scored: List[Tuple[int, dict]] = []
        for fact in facts:
            hay = f"{fact['topic']} {fact['value']}".lower()
            score = sum(1 for t in q_tokens if t in hay)
            if score > 0:
                scored.append((score, fact))
        scored.sort(key=lambda item: -item[0])
        if scored:
            return [f for _, f in scored[:limit]]
        return facts[:limit]

    def delete_user_facts(self, user_id: str) -> int:
        with self._lock:
            cur = self._conn.execute("DELETE FROM facts WHERE user_id = ?", (user_id,))
            self._conn.commit()
            self._sync_vault_unlocked(user_id, clear_topics=True)
            return cur.rowcount

    def migrate_user_data(self, from_user_id: str, to_user_id: str) -> dict:
        """Transfer all chats, facts, and recent memory topics from a guest ID into a login account."""
        src = (from_user_id or "").strip()
        dst = (to_user_id or "").strip()
        if not src or not dst or src == dst:
            return {"sessions_moved": 0, "facts_moved": 0}

        with self._lock:
            cur_sess = self._conn.execute(
                "UPDATE sessions SET user_id = ? WHERE user_id = ?",
                (dst, src),
            )
            sessions_moved = int(cur_sess.rowcount or 0)

            src_facts = self._conn.execute(
                "SELECT category, topic, value, added_at FROM facts WHERE user_id = ?",
                (src,),
            ).fetchall()
            facts_moved = 0
            for f in src_facts:
                res = self._conn.execute(
                    """
                    INSERT OR IGNORE INTO facts (user_id, category, topic, value, added_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (dst, f["category"], f["topic"], f["value"], f["added_at"]),
                )
                if res.rowcount:
                    facts_moved += 1
            self._conn.execute("DELETE FROM facts WHERE user_id = ?", (src,))

            # Merge recent_topics from source vault into destination vault before deleting guest folder
            src_vault = self._read_vault_unlocked(src)
            dst_vault = self._read_vault_unlocked(dst)
            merged_topics = list(dst_vault.get("recent_topics") or [])
            seen = {str(t.get("summary", "")).lower() for t in merged_topics}
            for t in src_vault.get("recent_topics") or []:
                summary = str(t.get("summary", "")).strip()
                if summary and summary.lower() not in seen:
                    merged_topics.append(t)
                    seen.add(summary.lower())
            merged_topics = merged_topics[:8]

            self._conn.commit()

            # Write destination vault cleanly preserving merged topics
            dst_vault_path = self._user_vault_path(dst)
            if not dst_vault_path.is_file():
                self._sync_vault_unlocked(dst)
            dst_data = self._read_vault_unlocked(dst)
            dst_data["recent_topics"] = merged_topics
            tmp = dst_vault_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(dst_data, indent=2, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, dst_vault_path)
            self._sync_vault_unlocked(dst)

            src_dir = self.users_dir / _safe_user_folder(src)
            if src_dir.is_dir():
                shutil.rmtree(src_dir, ignore_errors=True)

        return {"sessions_moved": sessions_moved, "facts_moved": facts_moved}

    @staticmethod
    def _derive_topic(text: str) -> str:
        m = re.match(r"^(?:my\s+)?([a-zA-Z0-9 _-]{2,30}?)\s+(?:is|are|=)\s+", text, re.I)
        if m:
            return m.group(1).strip().lower().replace(" ", "_")
        words = re.findall(r"[a-z0-9]+", text.lower())
        return "_".join(words[:3]) or "note"


def try_memory_intent(text: str, store: MemoryStore, user_id: str) -> Optional[str]:
    """Handle explicit remember/recall/list memory commands instantly without an LLM call."""
    stripped = text.strip()
    low = stripped.lower().rstrip(".?!").strip()

    m = re.match(
        r"^(?:please\s+)?(?:remember|yaad\s+rakho|yaad\s+rakhna|note\s+karo)\s+(?:that\s+|this\s+)?(.+)",
        stripped,
        re.I,
    )
    if m:
        val = m.group(1).strip().rstrip(".!?").strip()
        rec = store.save_fact(user_id, val)
        return f"Noted ({rec['category']}/{rec['topic']}): {rec['value']}"

    m = re.search(r"\bmy name is\s+(.+?)[.?!]*\s*$", stripped, re.I) or re.search(
        r"\bmera naam\s+(.+?)\s+hai\b", stripped, re.I
    )
    if m:
        name = m.group(1).strip()
        store.save_fact(user_id, name, topic="name", category="personal")
        return f"Noted — your name is {name}."

    m = (
        re.search(r"\bwhat(?:'s| is|s)\s+my\s+(.+)", low)
        or re.search(r"\bkya\s+(?:hai|tha|thi)\s+mer[aei]\s+(.+)", low)
        or re.search(r"\bwhat did i (?:tell you|say)\s+(?:about\s+)?(.+)", low)
    )
    if m:
        topic = m.group(1).strip()
        facts = store.recall_facts(user_id, query=topic, limit=3)
        q_tokens = set(re.findall(r"[a-z0-9]{2,}", topic.lower()))
        matched = [
            f for f in facts if any(t in f["topic"].lower() or t in f["value"].lower() for t in q_tokens)
        ]
        if not matched:
            return f"I don't have anything saved about '{topic}'."
        lines = "\n".join(f"- {f['value']}" for f in matched)
        return "Here's what I remember:\n" + lines

    if re.search(r"\b(what|kya)\b", low) and re.search(r"\b(remember|yaad)\b", low):
        facts = store.list_facts(user_id)
        vault = store.get_user_vault(user_id)
        topics = [t.get("summary", "") for t in (vault.get("recent_topics") or []) if t.get("summary")]
        if not facts and not topics:
            return "I don't have any memories saved for you yet."
        parts: List[str] = []
        if facts:
            parts.append(
                "Things I remember about you:\n"
                + "\n".join(f"- [{f['category']}] {f['topic']}: {f['value']}" for f in facts[:15])
            )
        if topics:
            parts.append("Recent ongoing topics:\n" + "\n".join(f"- {t}" for t in topics[:4]))
        return "\n\n".join(parts)

    return None
