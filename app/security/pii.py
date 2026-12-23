"""
PII redaction (data minimisation).

Before a question leaves our infrastructure for a third-party LLM, or is
stored in the shared answer cache, obvious identifiers are replaced with
placeholders. The user's own history keeps the original text, encrypted.

Patterns cover common Indian and international identifiers. This is a
best-effort safety net, not a guarantee; names and free-text addresses need
an NER model (e.g. Microsoft Presidio), listed in the README roadmap.
"""
from __future__ import annotations

import re

# Order matters: more specific patterns first.
_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("EMAIL", re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")),
    ("AADHAAR", re.compile(r"\b[2-9]\d{3}[\s-]?\d{4}[\s-]?\d{4}\b")),
    ("CARD", re.compile(r"\b(?:\d[ -]?){13,19}\b")),
    ("PAN", re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b")),
    ("PHONE", re.compile(r"(?:(?<=\s)|^)(?:\+?91[\s-]?|0)?[6-9]\d{9}\b|\+\d{1,3}[\s-]?\d{6,12}\b")),
    ("IP", re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")),
]


def redact(text: str) -> tuple[str, int]:
    """Return (redacted_text, number_of_replacements)."""
    total = 0
    for label, pattern in _PATTERNS:
        text, n = pattern.subn(f"[{label}]", text)
        total += n
    return text, total
