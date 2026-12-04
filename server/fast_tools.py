"""Instant offline fast-path replies and strict RPN arithmetic (no eval)."""
import re
from datetime import datetime
from typing import Callable, List, Optional, Tuple


def _time() -> str:
    return datetime.now().strftime("%I:%M %p").lstrip("0")


def _date() -> str:
    return datetime.now().strftime("%A, %d %B %Y")


def _greet() -> str:
    hour = datetime.now().hour
    part = "morning" if hour < 12 else "afternoon" if hour < 17 else "evening"
    return f"Good {part}! GINI here — bataiye, how can I help you today?"


_FASTPATH_RULES: List[Tuple[re.Pattern, Callable[[], str]]] = [
    (re.compile(r"^\s*(hi+|hell+o|hey+|namaste|namaskar|salaam|hola|yo)[!.\s]*$", re.I), _greet),
    (
        re.compile(r"\b(how are you|how r u|kaise ho|kya haal hai|kaisi ho|sab theek)\b", re.I),
        lambda: "Main ekdum badhiya hoon, ready to help. How are you doing?",
    ),
    (
        re.compile(r"\b(what.*time|time kya|kya time|time bata|current time|time kitna)\b", re.I),
        lambda: f"It's {_time()} right now.",
    ),
    (
        re.compile(r"\b(what.*(date|day).*(is it|today)|today'?s date|aaj ki date|aaj kaun sa din|date bata)\b", re.I),
        lambda: f"Today is {_date()}.",
    ),
    (
        re.compile(r"\b(what can you do|kya kar sakte ho|kya kar sakti ho|your features)\b", re.I),
        lambda: (
            "I run 100% locally with:\n"
            "- **Local AI chat**: powered by your Ollama `Modelfile` (`gini-1.5b` / `qwen2.5:1.5b`)\n"
            "- **Persistent Memory**: say `remember my favorite editor is Neovim` or `what is my ...`\n"
            "- **Local Docs RAG**: drop `.md`/`.txt` notes in `server/data/documents/` and ask about them\n"
            "- **Exact Math & Fast-path**: instant offline arithmetic like `(128 * 45) / 12 + 37`"
        ),
    ),
]


def try_fastpath(text: str) -> Optional[str]:
    for pattern, builder in _FASTPATH_RULES:
        if pattern.search(text):
            return builder()
    return None


# ── Strict Shunting-Yard Arithmetic Evaluator ────────────────────────────────
_PREFIX_RE = re.compile(
    r"^(?:please\s+)?(?:calculate|calc|compute|what(?:'s| is|s)|solve|evaluate)\s+", re.I
)
_WORD_OPS = [
    (re.compile(r"\bmultiplied\s+by\b", re.I), "*"),
    (re.compile(r"\bdivided\s+by\b", re.I), "/"),
    (re.compile(r"\bplus\b", re.I), "+"),
    (re.compile(r"\bminus\b", re.I), "-"),
    (re.compile(r"\btimes\b", re.I), "*"),
    (re.compile(r"\binto\b", re.I), "*"),
]
_TOKEN_RE = re.compile(r"\d+(?:\.\d+)?|[+\-*/%()]")
_NUMBER_RE = re.compile(r"^\d+(?:\.\d+)?$")
_PRECEDENCE = {"u-": 3, "*": 2, "/": 2, "%": 2, "+": 1, "-": 1}


def try_math(text: str) -> Optional[str]:
    expr = text.strip().rstrip("?!. ").strip()
    expr = _PREFIX_RE.sub("", expr, count=1).strip()
    for pattern, symbol in _WORD_OPS:
        expr = pattern.sub(symbol, expr)

    tokens = _TOKEN_RE.findall(expr)
    leftover = _TOKEN_RE.sub(" ", expr).strip()
    if leftover or not tokens:
        return None
    if not any(op in tokens for op in ("+", "-", "*", "/", "%")):
        return None

    result = _evaluate(tokens)
    if result is None:
        return None
    if isinstance(result, float) and result.is_integer():
        result = int(result)
    return f"The result is {result}."


def _evaluate(tokens: List[str]) -> Optional[float]:
    parsed: List[str] = []
    prev: Optional[str] = None
    for tok in tokens:
        if tok == "-" and (prev is None or prev in "+-*/%("):
            parsed.append("u-")
        else:
            parsed.append(tok)
        prev = tok

    output: List[str] = []
    ops: List[str] = []
    for tok in parsed:
        if _NUMBER_RE.match(tok):
            output.append(tok)
        elif tok == "u-":
            ops.append(tok)
        elif tok in _PRECEDENCE:
            while ops and ops[-1] != "(" and _PRECEDENCE.get(ops[-1], 0) >= _PRECEDENCE[tok]:
                output.append(ops.pop())
            ops.append(tok)
        elif tok == "(":
            ops.append(tok)
        elif tok == ")":
            while ops and ops[-1] != "(":
                output.append(ops.pop())
            if not ops:
                return None
            ops.pop()
        else:
            return None
    while ops:
        top = ops.pop()
        if top == "(":
            return None
        output.append(top)

    stack: List[float] = []
    for tok in output:
        if tok == "u-":
            if not stack:
                return None
            stack.append(-stack.pop())
        elif tok in _PRECEDENCE:
            if len(stack) < 2:
                return None
            b, a = stack.pop(), stack.pop()
            if tok in ("/", "%") and b == 0:
                return None
            if tok == "+":
                stack.append(a + b)
            elif tok == "-":
                stack.append(a - b)
            elif tok == "*":
                stack.append(a * b)
            elif tok == "/":
                stack.append(a / b)
            else:
                stack.append(a % b)
        elif _NUMBER_RE.match(tok):
            stack.append(float(tok))
        else:
            return None
    return stack[0] if len(stack) == 1 else None
