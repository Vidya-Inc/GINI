"""Local document keyword RAG over server/data/documents/*.md|*.txt (offline)."""
import re
from pathlib import Path
from typing import List

_CHUNK_SIZE = 700
_STOPWORDS = {
    "what", "does", "say", "about", "from", "with", "that", "this", "have",
    "your", "mine", "there", "where", "when", "which", "they", "them", "into",
    "tell", "please", "meri", "mere", "notes", "note", "docs", "files", "file",
    "documents", "document",
}
_NOTES_CUE_RE = re.compile(
    r"\b(my (notes|documents|docs|files)|in my (notes|documents|docs|files)|"
    r"from my (notes|documents|docs|files)|according to my|notes|vault|project|"
    r"vidya|echofy|bio.?forge|planner|calculator)\b",
    re.I,
)


def list_local_docs(docs_dir: Path) -> List[dict]:
    if not docs_dir.is_dir():
        return []
    files = []
    for path in sorted(docs_dir.iterdir()):
        if path.is_file() and path.suffix.lower() in (".md", ".txt"):
            files.append({"name": path.name, "bytes": path.stat().st_size})
    return files


def search_local_docs(docs_dir: Path, query: str, limit: int = 3) -> List[dict]:
    """Return top matching document chunks when the query matches local docs."""
    if not docs_dir.is_dir():
        return []

    raw_tokens = set(re.findall(r"[a-z0-9]{3,}", query.lower()))
    q_tokens = {t for t in raw_tokens if t not in _STOPWORDS}
    explicit_notes_ask = bool(_NOTES_CUE_RE.search(query))

    if not q_tokens and not explicit_notes_ask:
        return []

    scored = []
    for path in sorted(docs_dir.iterdir()):
        if not path.is_file() or path.suffix.lower() not in (".md", ".txt"):
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for idx in range(0, len(text), _CHUNK_SIZE):
            chunk = text[idx : idx + _CHUNK_SIZE].strip()
            if not chunk:
                continue
            low = chunk.lower()
            score = sum(1 for t in q_tokens if t in low)
            if score > 0 or (explicit_notes_ask and not q_tokens):
                scored.append((score, path.name, idx // _CHUNK_SIZE, chunk[:500]))

    scored.sort(key=lambda item: -item[0])
    # Require either explicit notes/project cue or >=2 token overlap to avoid noisy matches
    min_score = 1 if explicit_notes_ask else 2
    hits = [
        {"source": fname, "chunk": cidx, "score": s, "text": txt}
        for s, fname, cidx, txt in scored
        if s >= min_score or (explicit_notes_ask and not q_tokens)
    ]
    return hits[:limit]
