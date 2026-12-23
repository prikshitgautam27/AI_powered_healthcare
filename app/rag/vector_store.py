"""
Pickle-free FAISS vector store with an integrity manifest.

The previous version loaded LangChain's FAISS store with
`allow_dangerous_deserialization=True`, which unpickles a file from disk. A
tampered index file could then execute arbitrary code on the server. Here the
index is FAISS's own binary format, chunk text is plain JSON Lines, and a
SHA-256 manifest is verified before anything is loaded.

    vectorstore/
      index.faiss      FAISS IndexFlatIP (cosine on normalised vectors)
      chunks.jsonl     {"text", "source", "page"} per line, row-aligned with the index
      manifest.json    model, dimension, counts, file checksums, corpus version
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

import numpy as np

INDEX_FILE = "index.faiss"
CHUNKS_FILE = "chunks.jsonl"
MANIFEST_FILE = "manifest.json"
FORMAT_VERSION = 2


class VectorStoreError(RuntimeError):
    pass


class VectorStoreNotFound(VectorStoreError):
    pass


class IntegrityError(VectorStoreError):
    pass


@dataclass(frozen=True)
class Chunk:
    text: str
    source: str
    page: int | None = None


@dataclass(frozen=True)
class Hit:
    chunk: Chunk
    score: float
    rank: int


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


class VectorStore:
    def __init__(self, index, chunks: list[Chunk], manifest: dict):
        if index.ntotal != len(chunks):
            raise IntegrityError(f"Index has {index.ntotal} vectors but {len(chunks)} chunks.")
        self._index = index
        self._chunks = chunks
        self.manifest = manifest

    @property
    def version(self) -> str:
        return self.manifest.get("version", "unversioned")

    @property
    def size(self) -> int:
        return len(self._chunks)

    # ── Build / persist ────────────────────────────────────────────────
    @classmethod
    def build(cls, chunks: Iterable[Chunk], vectors: np.ndarray, embed_model: str) -> "VectorStore":
        import faiss

        chunks = list(chunks)
        vectors = np.ascontiguousarray(vectors, dtype="float32")
        if vectors.ndim != 2 or vectors.shape[0] != len(chunks):
            raise ValueError("vectors must be a (n_chunks, dim) array")
        index = faiss.IndexFlatIP(vectors.shape[1])
        index.add(vectors)
        manifest = {
            "format": FORMAT_VERSION,
            "embed_model": embed_model,
            "dim": int(vectors.shape[1]),
            "count": len(chunks),
            "sources": sorted({c.source for c in chunks}),
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        return cls(index, chunks, manifest)

    def save(self, directory: str | Path) -> Path:
        import faiss

        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        faiss.write_index(self._index, str(directory / INDEX_FILE))
        with (directory / CHUNKS_FILE).open("w", encoding="utf-8") as f:
            for c in self._chunks:
                f.write(json.dumps(asdict(c), ensure_ascii=False) + "\n")
        files = {name: _sha256(directory / name) for name in (INDEX_FILE, CHUNKS_FILE)}
        self.manifest["files"] = files
        self.manifest["version"] = hashlib.sha256(
            (files[INDEX_FILE] + files[CHUNKS_FILE] + self.manifest["embed_model"]).encode()
        ).hexdigest()[:16]
        (directory / MANIFEST_FILE).write_text(json.dumps(self.manifest, indent=2))
        return directory

    @classmethod
    def load(cls, directory: str | Path, expected_model: str | None = None) -> "VectorStore":
        import faiss

        directory = Path(directory)
        manifest_path = directory / MANIFEST_FILE
        if not manifest_path.exists():
            raise VectorStoreNotFound(
                f"No vector store at '{directory}'. Build it with: python -m scripts.ingest"
            )
        manifest = json.loads(manifest_path.read_text())
        for name, expected in manifest.get("files", {}).items():
            path = directory / name
            if not path.exists() or _sha256(path) != expected:
                raise IntegrityError(f"Checksum mismatch for {name}; refusing to load a tampered index.")
        if expected_model and manifest.get("embed_model") != expected_model:
            raise VectorStoreError(
                f"Index was built with '{manifest.get('embed_model')}' but the app is configured for "
                f"'{expected_model}'. Rebuild the index or change EMBED_MODEL."
            )
        index = faiss.read_index(str(directory / INDEX_FILE))
        with (directory / CHUNKS_FILE).open(encoding="utf-8") as f:
            chunks = [Chunk(**json.loads(line)) for line in f if line.strip()]
        return cls(index, chunks, manifest)

    # ── Query ──────────────────────────────────────────────────────────
    def search(self, vector: np.ndarray, k: int = 4) -> list[Hit]:
        q = np.ascontiguousarray(vector.reshape(1, -1), dtype="float32")
        scores, ids = self._index.search(q, min(k, self.size) or 1)
        return [
            Hit(chunk=self._chunks[i], score=float(s), rank=r)
            for r, (s, i) in enumerate(zip(scores[0], ids[0]))
            if i != -1
        ]
