"""
Embedding back-ends behind one small interface.

`embed()` always returns L2-normalised float32 vectors, so inner product ==
cosine similarity everywhere downstream (FAISS index and semantic cache).
"""
from __future__ import annotations

import hashlib
import re
import threading
from typing import Protocol, Sequence

import numpy as np


class Embedder(Protocol):
    model_name: str
    dim: int

    def embed(self, texts: Sequence[str]) -> np.ndarray: ...


class SentenceTransformerEmbedder:
    def __init__(self, model_name: str, device: str = "cpu", batch_size: int = 64):
        from sentence_transformers import SentenceTransformer  # heavy import, keep lazy

        self._model = SentenceTransformer(model_name, device=device)
        self._lock = threading.Lock()
        self._batch_size = batch_size
        self.model_name = model_name
        self.dim = int(self._model.get_sentence_embedding_dimension())

    def embed(self, texts: Sequence[str]) -> np.ndarray:
        with self._lock:
            vectors = self._model.encode(
                list(texts), batch_size=self._batch_size, normalize_embeddings=True,
                convert_to_numpy=True, show_progress_bar=len(texts) > 1000,
            )
        return np.asarray(vectors, dtype="float32")


class OnnxEmbedder:
    """The same MiniLM model through ONNX Runtime: no PyTorch, so it fits small hosts (512 MB)."""

    def __init__(self, model_name: str, threads: int | None = 1, batch_size: int = 32):
        from fastembed import TextEmbedding  # keep lazy: optional dependency

        self._model = TextEmbedding(model_name, threads=threads)
        self._lock = threading.Lock()
        self._batch_size = batch_size
        self.model_name = model_name
        self.dim = int(self.embed(["dimension probe"]).shape[1])

    def embed(self, texts: Sequence[str]) -> np.ndarray:
        with self._lock:
            vectors = np.asarray(list(self._model.embed(list(texts), batch_size=self._batch_size)), dtype="float32")
        return vectors / np.clip(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-12, None)


def create_embedder(backend: str, model_name: str, threads: int | None = 1) -> Embedder:
    if backend == "hashing":
        return HashingEmbedder()
    if backend == "onnx":
        return OnnxEmbedder(model_name, threads=threads)
    if backend == "sentence-transformers":
        return SentenceTransformerEmbedder(model_name)
    raise ValueError(f"Unknown EMBED_BACKEND '{backend}'.")


_TOKEN_RE = re.compile(r"[a-z0-9]+")
_STOPWORDS = frozenset(
    "a an and are as at be by can do does for from how i in is it me my of on or "
    "please should tell the to what when which who why with you your about".split()
)


class HashingEmbedder:
    """Dependency-free lexical embedder for tests, CI and offline demos."""

    model_name = "hashing-bow-v1"

    def __init__(self, dim: int = 384):
        self.dim = dim

    def _vector(self, text: str) -> np.ndarray:
        v = np.zeros(self.dim, dtype="float32")
        for tok in _TOKEN_RE.findall(text.lower()):
            if tok in _STOPWORDS:
                continue
            h = int.from_bytes(hashlib.blake2b(tok.encode(), digest_size=8).digest(), "little")
            v[h % self.dim] += 1.0
        n = np.linalg.norm(v)
        return v / n if n else v

    def embed(self, texts: Sequence[str]) -> np.ndarray:
        return np.vstack([self._vector(t) for t in texts]).astype("float32")
