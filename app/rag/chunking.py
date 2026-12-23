"""
Text cleaning and recursive chunking (no LangChain dependency).

Splits on the coarsest separator that keeps pieces under `chunk_size`, then
greedily packs pieces into chunks with `overlap` characters carried over,
so sentences are rarely cut mid-way.
"""
from __future__ import annotations

import re

SEPARATORS = ("\n\n", "\n", ". ", "; ", ", ", " ")


def clean_page_text(text: str) -> str:
    text = text.replace("\u00ad", "")                    # soft hyphens
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)          # re-join hyphenated line breaks
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = re.sub(r"(?<!\n)\n(?!\n)", " ", text)          # unwrap single line breaks
    return text.strip()


def _split(text: str, size: int, seps: tuple[str, ...]) -> list[str]:
    if len(text) <= size:
        return [text]
    if not seps:
        return [text[i:i + size] for i in range(0, len(text), size)]
    sep, rest = seps[0], seps[1:]
    if sep not in text:
        return _split(text, size, rest)
    pieces: list[str] = []
    parts = text.split(sep)
    for i, part in enumerate(parts):
        piece = part + (sep if i < len(parts) - 1 else "")
        pieces.extend(_split(piece, size, rest) if len(piece) > size else [piece])
    return pieces


def chunk_text(text: str, chunk_size: int = 800, overlap: int = 120) -> list[str]:
    if overlap >= chunk_size:
        raise ValueError("overlap must be smaller than chunk_size")
    chunks: list[str] = []
    current = ""
    for piece in _split(text, chunk_size, SEPARATORS):
        if len(current) + len(piece) > chunk_size and current:
            chunks.append(current.strip())
            tail = current[-overlap:] if overlap else ""
            # start the overlap at a word boundary
            current = tail[tail.find(" ") + 1:] if " " in tail else tail
        current += piece
    if current.strip():
        chunks.append(current.strip())
    return [c for c in chunks if len(c) > 40]
