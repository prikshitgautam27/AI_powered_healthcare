"""
The orchestrator: a deterministic agent loop over four tools.

    plan     router.route_question      → canned reply? stop (0 LLM calls)
    act      cache.lookup_exact         → hit? stop (0 LLM calls, 0 embeddings)
    act      embed once                 → reused for the cache AND the vector search
    act      cache.lookup_semantic      → hit? stop (0 LLM calls)
    act      vector_store.search
    reflect  relevance gate             → nothing relevant? stop (0 LLM calls)
    act      llm.stream                 → 1 LLM call, streamed token by token
    learn    cache.store                → the next similar question is free

The output is a stream of event dicts, consumed by the SSE endpoint and the MCP server.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Iterator

from ..security.pii import redact
from .cache import SemanticCache, normalize_query, query_hash
from .embeddings import Embedder
from .llm import LLMClient, LLMError, Usage
from .prompts import NO_CONTEXT_REPLY, build_messages
from .router import Route, is_followup, route_question
from .vector_store import Hit, VectorStore

log = logging.getLogger("mediquery.pipeline")


@dataclass
class RagSettings:
    retrieval_k: int = 4
    min_score: float = 0.30
    max_tokens: int = 600
    temperature: float = 0.2
    cache_enabled: bool = True
    emergency_number: str = "112"
    crisis_line: str = "Tele-MANAS on 14416"


def serialize_sources(hits: list[Hit], excerpt_chars: int = 600) -> list[dict]:
    return [{
        "n": i,
        "source": h.chunk.source,
        "page": h.chunk.page,
        "score": round(h.score, 3),
        "excerpt": h.chunk.text[:excerpt_chars] + ("…" if len(h.chunk.text) > excerpt_chars else ""),
    } for i, h in enumerate(hits, 1)]


class RagService:
    def __init__(self, *, embedder: Embedder, store: VectorStore, llm: LLMClient,
                 cache: SemanticCache | None, settings: RagSettings):
        self.embedder = embedder
        self.store = store
        self.llm = llm
        self.cache = cache
        self.settings = settings

    # Tool exposed directly (e.g. via MCP) so external agents can use their own LLM.
    def search(self, query: str, k: int | None = None) -> list[dict]:
        redacted, _ = redact(query)
        vector = self.embedder.embed([redacted])[0]
        return serialize_sources(self.store.search(vector, k or self.settings.retrieval_k))

    def answer(self, question: str, history: list[dict] | None = None) -> Iterator[dict]:
        s = self.settings
        t0 = time.perf_counter()
        history = history or []

        def done(route: str, answer: str, usage: Usage | None = None, **extra) -> dict:
            usage = usage or Usage()
            return {"type": "done", "route": route, "answer": answer,
                    "latency_ms": int((time.perf_counter() - t0) * 1000),
                    "usage": {"prompt_tokens": usage.prompt_tokens, "completion_tokens": usage.completion_tokens},
                    **extra}

        # 1. PLAN ─ route without an LLM
        decision = route_question(question, s.emergency_number, s.crisis_line)
        if decision.reply:
            yield {"type": "meta", "route": decision.route.value, "cached": False, "sources": []}
            yield {"type": "token", "text": decision.reply}
            yield done(decision.route.value, decision.reply)
            return

        # 2. Minimise data sent to third parties and to the shared cache
        redacted, n_pii = redact(question)
        if n_pii:
            log.info("redacted %d PII item(s) before retrieval/LLM", n_pii)
        redacted_history = [{"role": t["role"], "content": redact(t["content"])[0]} for t in history]

        followup = bool(history) and is_followup(redacted)
        cacheable = s.cache_enabled and self.cache is not None and not followup
        if followup:
            last_user = next((t["content"] for t in reversed(redacted_history) if t["role"] == "user"), "")
            retrieval_query = f"{last_user} {redacted}"  # history-aware retrieval without an extra LLM call
        else:
            retrieval_query = redacted

        normalized = normalize_query(redacted)
        qhash = query_hash(normalized)

        # 3. ACT ─ exact cache (no embedding needed)
        hit = self.cache.lookup_exact(qhash) if cacheable else None

        # 4. ACT ─ embed once, reuse for semantic cache and vector search
        vector = None
        if hit is None:
            vector = self.embedder.embed([retrieval_query])[0]
            if cacheable:
                hit = self.cache.lookup_semantic(vector, normalized)

        if hit:
            yield {"type": "meta", "route": "cache", "cached": True, "cache_kind": hit.kind,
                   "similarity": round(hit.similarity, 3), "sources": hit.sources,
                   "safety_notice": decision.safety_notice}
            yield {"type": "token", "text": hit.answer}
            yield done("cache", hit.answer, tokens_saved=hit.cost_tokens)
            return

        # 5. ACT ─ retrieve
        hits = [h for h in self.store.search(vector, s.retrieval_k) if h.score >= s.min_score]

        # 6. REFLECT ─ relevance gate: don't pay for an LLM call that can only say "I don't know"
        if not hits:
            yield {"type": "meta", "route": "no_context", "cached": False, "sources": [],
                   "safety_notice": decision.safety_notice}
            yield {"type": "token", "text": NO_CONTEXT_REPLY}
            yield done("no_context", NO_CONTEXT_REPLY)
            return

        sources = serialize_sources(hits)
        yield {"type": "meta", "route": Route.RAG.value, "cached": False, "sources": sources,
               "model": self.llm.model, "safety_notice": decision.safety_notice, "followup": followup}

        # 7. ACT ─ one streamed LLM call
        usage = Usage()
        parts: list[str] = []
        try:
            for piece in self.llm.stream(build_messages(redacted, hits, redacted_history),
                                         max_tokens=s.max_tokens, temperature=s.temperature, usage=usage):
                parts.append(piece)
                yield {"type": "token", "text": piece}
        except LLMError as exc:
            yield {"type": "error", "message": f"{exc} Please try again in a moment."}
            return

        answer = "".join(parts).strip()
        if not answer:
            log.warning("empty completion from %s", self.llm.model)
            yield {"type": "error", "message": "The model returned an empty answer. Please try again."}
            return
        if not usage.total:  # provider didn't report usage → conservative estimate
            usage = Usage(prompt_tokens=len(str(build_messages(redacted, hits, redacted_history))) // 4,
                          completion_tokens=len(answer) // 4)

        # 8. LEARN ─ cache standalone answers for next time
        if cacheable:
            try:
                self.cache.store(qhash, normalized, vector, answer, sources, usage.total)
            except Exception:
                log.exception("cache store failed (answer still returned)")

        yield done(Route.RAG.value, answer, usage)
