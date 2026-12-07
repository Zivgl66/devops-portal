"""Scrub secrets out of tool output and cap its size before the model (or the run log) sees it."""

import re

MAX_CHARS = 6000
HEAD, TAIL = 4200, 1500

_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
     "[REDACTED PRIVATE KEY]"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"), "[REDACTED JWT]"),
    (re.compile(r"\b(AKIA|ASIA)[0-9A-Z]{16}\b"), "[REDACTED AWS KEY ID]"),
    (re.compile(r"(?i)\b(bearer|token)\s+[A-Za-z0-9._~+/=-]{12,}"), r"\1 [REDACTED]"),
    # user:password@ in URLs and connection strings
    (re.compile(r"([a-z][a-z0-9+.-]*://)[^/\s:@'\"]+:[^/\s@'\"]+@", re.I), r"\1[REDACTED]@"),
    # key=value / key: value for secret-looking keys
    (re.compile(
        r"(?i)\b([a-z0-9_.-]*(?:password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key|"
        r"private[_-]?key|client[_-]?secret)[a-z0-9_.-]*)(\s*[:=]\s*)([\"']?)[^\s\"',;}]+"),
     r"\1\2\3[REDACTED]"),
]  # fmt: skip


def redact(text: str) -> str:
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def truncate(text: str, limit: int = MAX_CHARS) -> str:
    if len(text) <= limit:
        return text
    head, tail = text[: min(HEAD, limit - TAIL)], text[-TAIL:]
    return f"{head}\n... [{len(text) - len(head) - len(tail)} characters cut] ...\n{tail}"


def clean(text: str) -> str:
    """What every tool result goes through: redact, then truncate."""
    return truncate(redact(text))
