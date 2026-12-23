"""
Two-tier answer cache. This is what stops repeat LLM calls.

Tier 1 (exact)    SHA-256 of the normalised, PII-redacted question → one indexed
                  DB lookup. Costs no embedding and no LLM call.
Tier 2 (semantic) cosine similarity of question embeddings in an in-memory
                  FAISS index. "What are the symptoms of diabetes?" and
                  "diabetes symptoms" share one answer.

Guard rails against wrong reuse:
  * A high similarity threshold (default 0.92).
  * A lexical guard: numbers and negations must match, so "type 1 diabetes"
    never reuses "type 2 diabetes", and "can I take X" never reuses
    "can I NOT take X".
  * Entries are bound to a corpus version (index + model + prompt) and a TTL.
  * Follow-up questions that depend on chat history are never cached.

The DB is the source of truth; each worker keeps a FAISS mirror that syncs
incrementally, so it works with several gunicorn workers. At larger scale,
swap the mirror for Redis vector search or pgvector (see README).
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time
from dataclasses import dataclass
from datetime import timedelta

import numpy as np

from ..extensions import db
from ..models import CacheEntry, utcnow

log = logging.getLogger("mediquery.cache")

_NEGATIONS = re.compile(r"\b(not|no|never|without|avoid|don'?t|doesn'?t|can'?t|cannot|shouldn'?t|isn'?t)\b")
_NUMBERS = re.compile(r"\d+(?:\.\d+)?")


def normalize_query(text: str) -> str:
    text = " ".join(text.lower().split())
    return text.strip(" ?.!")


def query_hash(normalized: str) -> str:
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def lexically_compatible(a: str, b: str) -> bool:
    return (set(_NUMBERS.findall(a)) == set(_NUMBERS.findall(b))
            and bool(_NEGATIONS.search(a)) == bool(_NEGATIONS.search(b)))


@dataclass
class CachedAnswer:
    entry_id: int
    answer: str
    sources: list[dict]
    similarity: float
    kind: str  # "exact" | "semantic"
    cost_tokens: int


class SemanticCache:
    SYNC_INTERVAL_SECONDS = 15

    def __init__(self, dim: int, corpus_version: str, threshold: float = 0.92, ttl_hours: int = 168):
        import faiss

        self.dim = dim
        self.corpus_version = corpus_version
        self.threshold = threshold
        self.ttl = timedelta(hours=ttl_hours)
        self._faiss = faiss
        self._index = faiss.IndexIDMap2(faiss.IndexFlatIP(dim))
        self._max_loaded_id = 0
        self._last_sync = 0.0
        self._lock = threading.RLock()

    def _cutoff(self):
        return utcnow() - self.ttl

    def _live(self):
        return CacheEntry.query.filter(
            CacheEntry.corpus_version == self.corpus_version,
            CacheEntry.created_at >= self._cutoff(),
        )

    def sync(self, force: bool = False) -> None:
        """Pull entries written by other workers since our last sync."""
        if not force and time.monotonic() - self._last_sync < self.SYNC_INTERVAL_SECONDS:
            return
        with self._lock:
            rows = (db.session.query(CacheEntry.id, CacheEntry.embedding)
                    .filter(CacheEntry.corpus_version == self.corpus_version,
                            CacheEntry.created_at >= self._cutoff(),
                            CacheEntry.id > self._max_loaded_id)
                    .order_by(CacheEntry.id).all())
            if rows:
                ids = np.array([r.id for r in rows], dtype="int64")
                vecs = np.vstack([np.frombuffer(r.embedding, dtype="float32") for r in rows])
                self._index.add_with_ids(vecs, ids)
                self._max_loaded_id = int(ids.max())
            self._last_sync = time.monotonic()

    def _to_answer(self, entry: CacheEntry, similarity: float, kind: str) -> CachedAnswer:
        entry.hits += 1
        entry.last_hit_at = utcnow()
        db.session.commit()
        return CachedAnswer(entry.id, entry.answer, json.loads(entry.sources_json), similarity, kind, entry.cost_tokens)

    def lookup_exact(self, qhash: str) -> CachedAnswer | None:
        entry = self._live().filter(CacheEntry.query_hash == qhash).order_by(CacheEntry.id.desc()).first()
        return self._to_answer(entry, 1.0, "exact") if entry else None

    def lookup_semantic(self, vector: np.ndarray, normalized: str) -> CachedAnswer | None:
        self.sync()
        with self._lock:
            if self._index.ntotal == 0:
                return None
            scores, ids = self._index.search(vector.reshape(1, -1).astype("float32"), 3)
        for score, entry_id in zip(scores[0], ids[0]):
            if entry_id == -1 or score < self.threshold:
                break
            entry = db.session.get(CacheEntry, int(entry_id))
            if not entry or entry.created_at < self._cutoff() or entry.corpus_version != self.corpus_version:
                continue
            if lexically_compatible(normalized, entry.query_text):
                return self._to_answer(entry, float(score), "semantic")
        return None

    def store(self, qhash: str, normalized: str, vector: np.ndarray, answer: str,
              sources: list[dict], cost_tokens: int) -> int:
        entry = CacheEntry(
            query_hash=qhash, corpus_version=self.corpus_version, query_text=normalized,
            embedding=np.asarray(vector, dtype="float32").tobytes(), answer=answer,
            sources_json=json.dumps(sources), cost_tokens=cost_tokens,
        )
        db.session.add(entry)
        db.session.commit()
        with self._lock:
            self._index.add_with_ids(vector.reshape(1, -1).astype("float32"), np.array([entry.id], dtype="int64"))
            self._max_loaded_id = max(self._max_loaded_id, entry.id)
        return entry.id
