"""Builds the RagService once per process (thread-safe, lazy)."""
from __future__ import annotations

import hashlib
import logging
import threading
from pathlib import Path

from flask import Flask, current_app

from .cache import SemanticCache
from .embeddings import HashingEmbedder, SentenceTransformerEmbedder
from .llm import FakeLLM, GroqLLM
from .pipeline import RagService, RagSettings
from .prompts import PROMPT_VERSION
from .vector_store import VectorStore, VectorStoreError

log = logging.getLogger("mediquery.rag")
_build_lock = threading.Lock()


class RagUnavailable(RuntimeError):
    """The assistant cannot answer right now (missing index, key, etc.)."""


def build_rag_service(app: Flask) -> RagService:
    cfg = app.config

    if cfg["EMBED_BACKEND"] == "hashing":
        embedder = HashingEmbedder()
    else:
        embedder = SentenceTransformerEmbedder(cfg["EMBED_MODEL"])

    try:
        store = VectorStore.load(Path(cfg["VECTORSTORE_DIR"]), expected_model=embedder.model_name)
    except VectorStoreError as exc:
        raise RagUnavailable(str(exc)) from exc

    provider = cfg["LLM_PROVIDER"].lower()
    if provider == "groq":
        if not cfg.get("GROQ_API_KEY"):
            raise RagUnavailable("GROQ_API_KEY is not configured on the server.")
        llm = GroqLLM(cfg["GROQ_API_KEY"], cfg["GROQ_MODEL"], timeout=cfg["LLM_TIMEOUT_SECONDS"],
                      reasoning_effort=cfg["LLM_REASONING_EFFORT"])
    elif provider == "fake":
        llm = FakeLLM()
    else:
        raise RagUnavailable(f"Unknown LLM_PROVIDER '{provider}'.")

    # Any change to corpus, embedding model, LLM or prompt invalidates cached answers.
    corpus_version = hashlib.sha256(
        f"{store.version}|{embedder.model_name}|{llm.model}|{PROMPT_VERSION}".encode()
    ).hexdigest()[:24]
    cache = SemanticCache(embedder.dim, corpus_version, cfg["CACHE_SIMILARITY_THRESHOLD"],
                          cfg["CACHE_TTL_HOURS"]) if cfg["CACHE_ENABLED"] else None
    if cache:
        cache.sync(force=True)

    settings = RagSettings(
        retrieval_k=cfg["RETRIEVAL_K"], min_score=cfg["RETRIEVAL_MIN_SCORE"],
        max_tokens=cfg["LLM_MAX_TOKENS"], temperature=cfg["LLM_TEMPERATURE"],
        cache_enabled=cfg["CACHE_ENABLED"], emergency_number=cfg["EMERGENCY_NUMBER"],
        crisis_line=cfg["CRISIS_LINE"],
    )
    log.info("RAG ready: %d chunks, embedder=%s, llm=%s, cache=%s",
             store.size, embedder.model_name, llm.model, "on" if cache else "off")
    return RagService(embedder=embedder, store=store, llm=llm, cache=cache, settings=settings)


def get_rag_service(app: Flask | None = None) -> RagService:
    app = app or current_app._get_current_object()
    service = app.extensions.get("rag")
    if service is None:
        with _build_lock:
            service = app.extensions.get("rag")
            if service is None:
                service = build_rag_service(app)
                app.extensions["rag"] = service
    return service
