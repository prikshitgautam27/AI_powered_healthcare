"""
LLM provider abstraction. The pipeline depends only on `LLMClient`, so moving
from Groq to Gemini, OpenAI, Claude or a self-hosted vLLM is one new class,
not a rewrite.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Iterator, Protocol

log = logging.getLogger("mediquery.llm")


class LLMError(RuntimeError):
    pass


@dataclass
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0

    @property
    def total(self) -> int:
        return self.prompt_tokens + self.completion_tokens


class LLMClient(Protocol):
    model: str

    def stream(self, messages: list[dict], *, max_tokens: int, temperature: float,
               usage: Usage) -> Iterator[str]: ...


def _get(obj, key):
    if obj is None:
        return None
    return obj.get(key) if isinstance(obj, dict) else getattr(obj, key, None)


class GroqLLM:
    def __init__(self, api_key: str, model: str, timeout: float = 30, max_retries: int = 2,
                 reasoning_effort: str = "low"):
        from groq import Groq

        self._client = Groq(api_key=api_key, timeout=timeout, max_retries=max_retries)
        self.model = model
        # Only gpt-oss models accept this field; others reject the request.
        self._extra = {"reasoning_effort": reasoning_effort} if "gpt-oss" in model and reasoning_effort else None

    def stream(self, messages, *, max_tokens, temperature, usage: Usage) -> Iterator[str]:
        try:
            response = self._client.chat.completions.create(
                model=self.model, messages=messages, max_tokens=max_tokens,
                temperature=temperature, stream=True, extra_body=self._extra,
            )
            for chunk in response:
                if chunk.choices:
                    delta = chunk.choices[0].delta.content
                    if delta:
                        yield delta
                u = _get(chunk, "usage") or _get(_get(chunk, "x_groq"), "usage")
                if u:
                    usage.prompt_tokens = int(_get(u, "prompt_tokens") or 0)
                    usage.completion_tokens = int(_get(u, "completion_tokens") or 0)
        except Exception as exc:  # network, auth, rate-limit, timeout
            log.warning("groq call failed: %s", type(exc).__name__)
            raise LLMError("The language model is temporarily unavailable.") from exc


class FakeLLM:
    """Deterministic LLM for tests and offline demos. Counts its calls."""

    model = "fake-llm"

    def __init__(self, reply: str = "Based on the encyclopedia [1], here is a concise answer."):
        self.reply = reply
        self.calls = 0
        self.last_messages: list[dict] | None = None

    def stream(self, messages, *, max_tokens, temperature, usage: Usage) -> Iterator[str]:
        self.calls += 1
        self.last_messages = messages
        usage.prompt_tokens = sum(len(m["content"]) for m in messages) // 4
        words = self.reply.split(" ")
        usage.completion_tokens = len(words)
        for i, w in enumerate(words):
            yield w if i == 0 else " " + w
