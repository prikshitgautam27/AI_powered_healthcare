"""
Database models.

Anything a user types, and anything generated for them, is stored in an
EncryptedText column. Metadata needed for indexing and analytics (timestamps,
token counts, cache flags) stays in plaintext because it reveals nothing about
health.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

from flask_login import UserMixin

from .extensions import db
from .security.crypto import EncryptedText


def utcnow() -> datetime:
    """Naive UTC (portable across SQLite and Postgres)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def iso(dt: datetime | None) -> str | None:
    return dt.isoformat(timespec="seconds") + "Z" if dt else None


class User(UserMixin, db.Model):
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(32), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    last_login_at = db.Column(db.DateTime)
    failed_logins = db.Column(db.Integer, default=0, nullable=False)
    locked_until = db.Column(db.DateTime)
    # Bumped on password change → invalidates every other session.
    session_version = db.Column(db.Integer, default=1, nullable=False)

    conversations = db.relationship(
        "Conversation", back_populates="user", cascade="all, delete-orphan", lazy="dynamic"
    )

    def get_id(self) -> str:
        return f"{self.id}:{self.session_version}"

    def is_locked(self) -> bool:
        return bool(self.locked_until and self.locked_until > utcnow())


class Conversation(db.Model):
    __tablename__ = "conversations"

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    title = db.Column(EncryptedText, nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    updated_at = db.Column(db.DateTime, default=utcnow, nullable=False, index=True)

    user = db.relationship("User", back_populates="conversations")
    messages = db.relationship(
        "Message", back_populates="conversation", cascade="all, delete-orphan", order_by="Message.id"
    )

    def to_summary(self, message_count: int | None = None) -> dict:
        return {
            "id": self.id,
            "title": self.title,
            "created_at": iso(self.created_at),
            "updated_at": iso(self.updated_at),
            "message_count": message_count,
        }


class Message(db.Model):
    __tablename__ = "messages"

    id = db.Column(db.Integer, primary_key=True)
    conversation_id = db.Column(
        db.String(36), db.ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    role = db.Column(db.String(16), nullable=False)  # "user" | "assistant"
    content = db.Column(EncryptedText, nullable=False)
    sources_json = db.Column(EncryptedText)
    safety_notice = db.Column(EncryptedText)
    route = db.Column(db.String(32))            # rag | cache | greeting | no_context | crisis ...
    cached = db.Column(db.Boolean, default=False, nullable=False)
    prompt_tokens = db.Column(db.Integer, default=0, nullable=False)
    completion_tokens = db.Column(db.Integer, default=0, nullable=False)
    latency_ms = db.Column(db.Integer, default=0, nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)

    conversation = db.relationship("Conversation", back_populates="messages")

    @property
    def sources(self) -> list[dict]:
        return json.loads(self.sources_json) if self.sources_json else []

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "role": self.role,
            "content": self.content,
            "sources": self.sources,
            "safety_notice": self.safety_notice,
            "route": self.route,
            "cached": self.cached,
            "usage": {"prompt_tokens": self.prompt_tokens, "completion_tokens": self.completion_tokens},
            "latency_ms": self.latency_ms,
            "created_at": iso(self.created_at),
        }


class CacheEntry(db.Model):
    """
    Shared answer cache. Questions are PII-redacted before they get here and
    the stored text is still encrypted. Entries are bound to a corpus version
    (vector index + model + prompt), so rebuilding any of them invalidates
    stale answers automatically.
    """

    __tablename__ = "answer_cache"

    id = db.Column(db.Integer, primary_key=True)
    query_hash = db.Column(db.String(64), nullable=False, index=True)
    corpus_version = db.Column(db.String(64), nullable=False, index=True)
    query_text = db.Column(EncryptedText, nullable=False)
    embedding = db.Column(db.LargeBinary, nullable=False)
    answer = db.Column(EncryptedText, nullable=False)
    sources_json = db.Column(EncryptedText, nullable=False)
    cost_tokens = db.Column(db.Integer, default=0, nullable=False)
    hits = db.Column(db.Integer, default=0, nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False, index=True)
    last_hit_at = db.Column(db.DateTime)


class AuditEvent(db.Model):
    __tablename__ = "audit_events"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, index=True)  # no FK: survives account deletion
    event = db.Column(db.String(64), nullable=False, index=True)
    ip_hmac = db.Column(db.String(64))
    detail = db.Column(db.String(255), default="")
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False, index=True)
