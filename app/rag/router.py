"""
Intent router: the "plan" step of the agent, done without an LLM.

A planning call to an LLM costs tokens and adds about 300–800 ms on *every* message.
Most routing decisions for a single-corpus assistant are predictable, so a
deterministic router decides which tool is needed:

  greeting / thanks / identity  → canned reply           (0 LLM calls)
  first-person crisis language  → crisis-support reply   (0 LLM calls)
  medical question              → cache → retrieve → LLM (0 or 1 LLM call)

Emergency phrasing adds a safety notice but still answers the question.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum


class Route(str, Enum):
    GREETING = "greeting"
    CRISIS = "crisis"
    RAG = "rag"


@dataclass
class RouteDecision:
    route: Route
    reply: str | None = None
    safety_notice: str | None = None


_GREETING = re.compile(r"^(hi+|hello|hey|hiya|namaste|good (morning|afternoon|evening)|yo)\b[\s!.,]*$", re.I)
_THANKS = re.compile(r"^(thanks|thank you|thx|ty|ok|okay|cool|great|got it|bye|goodbye)\b[\s\w!.,]{0,25}$", re.I)
_IDENTITY = re.compile(r"\b(who|what) are you\b|\bwhat can you do\b|\bhow do you work\b", re.I)
_CRISIS = re.compile(
    r"\b(i|i'm|im|i am|i've|ive)\b.{0,40}\b(kill myself|end my life|suicid\w*|want to die|"
    r"hurt myself|harm myself|self[- ]harm)\b", re.I)
_SUICIDE_TOPIC = re.compile(r"\bsuicid\w*|self[- ]harm\b", re.I)
_EMERGENCY = re.compile(
    r"\b(chest pain|can'?t breathe|cannot breathe|trouble breathing|difficulty breathing|unconscious|"
    r"not breathing|seizure|overdos\w*|poison\w*|severe bleeding|heart attack|anaphyla\w*|"
    r"face drooping|slurred speech)\b", re.I)


def route_question(question: str, emergency_number: str, crisis_line: str) -> RouteDecision:
    q = question.strip()

    if _CRISIS.search(q):
        return RouteDecision(Route.CRISIS, reply=(
            "I'm really sorry you're feeling this way. You deserve support right now, and you don't "
            f"have to go through this alone.\n\nPlease reach out to **{crisis_line}** (free, confidential, "
            f"24/7), or call **{emergency_number}** if you are in immediate danger. If you can, tell "
            "someone you trust what's happening and stay with them.\n\nI'm here to talk if it helps. "
            "What's been going on?"
        ))

    if _GREETING.match(q):
        return RouteDecision(Route.GREETING, reply=(
            "Hello! I'm MediQuery. Ask me about a condition, symptom, test or treatment and I'll answer "
            "from the Gale Encyclopedia of Medicine, with the source passages cited."
        ))
    if _THANKS.match(q):
        return RouteDecision(Route.GREETING, reply="You're welcome! Ask me anything else whenever you like.")
    if _IDENTITY.search(q) and len(q) < 80:
        return RouteDecision(Route.GREETING, reply=(
            "I'm MediQuery, a retrieval-augmented assistant. I search the Gale Encyclopedia of Medicine "
            "for the passages most relevant to your question and write an answer grounded only in them, "
            "with numbered citations. I can't diagnose you or replace a doctor."
        ))

    notice = None
    if _EMERGENCY.search(q):
        notice = (f"If this is happening right now, call {emergency_number} or go to the nearest "
                  "emergency department. Don't wait for an online answer.")
    elif _SUICIDE_TOPIC.search(q):
        notice = f"If you're struggling, support is available: {crisis_line}."
    return RouteDecision(Route.RAG, safety_notice=notice)


_FOLLOWUP_START = re.compile(
    r"^(and|also|but|so|then|what about|how about|tell me more|more on|explain (that|it|more)|"
    r"why( is| does| do)? (that|it|this)|is (it|that|this)|are (they|those|these)|can (it|they))\b", re.I)
_PRONOUN = re.compile(r"\b(it|its|this|that|these|those|they|them|their|the same)\b", re.I)


def is_followup(question: str) -> bool:
    """Heuristic: short questions leaning on earlier context ('what about in children?')."""
    q = question.strip()
    words = q.split()
    if _FOLLOWUP_START.search(q):
        return True
    return len(words) <= 8 and bool(_PRONOUN.search(q))
