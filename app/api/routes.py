"""
JSON + Server-Sent-Events API used by the chat UI.

Every conversation lookup is scoped to the signed-in user (no IDOR): a
conversation belonging to someone else is indistinguishable from one that
does not exist.
"""
from __future__ import annotations

import json
import logging

from flask import Blueprint, Response, abort, current_app, jsonify, request, stream_with_context
from flask_login import current_user, login_required

from ..chat.routes import usage_stats
from ..extensions import db, limiter
from ..models import Conversation, Message, utcnow
from ..rag.service import RagUnavailable, get_rag_service
from ..security.audit import audit

bp = Blueprint("api", __name__, url_prefix="/api")
log = logging.getLogger("mediquery.api")


def _owned_conversation(conversation_id: str) -> Conversation:
    conv = db.session.get(Conversation, conversation_id) if conversation_id else None
    if not conv or conv.user_id != current_user.id:
        abort(404)
    return conv


def _make_title(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= 60 else text[:57].rstrip() + "…"


def _sse(event: dict) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"


# ── Health ────────────────────────────────────────────────────────────────
@bp.get("/health")
def health():
    return jsonify(status="ok")


@bp.get("/ready")
def ready():
    try:
        db.session.execute(db.text("SELECT 1"))
    except Exception:
        return jsonify(status="degraded", database=False), 503
    return jsonify(status="ok", database=True, rag_loaded="rag" in current_app.extensions)


# ── Conversations (history) ───────────────────────────────────────────────
@bp.get("/conversations")
@login_required
def list_conversations():
    """List the user's conversations, newest first. ?q= searches titles and messages.

    Content is encrypted, so search decrypts the user's own rows in the app
    tier. That is fine for per-user volumes; see README for the scale-out plan.
    """
    q = (request.args.get("q") or "").strip().lower()[:100]
    limit = min(int(request.args.get("limit", 200)), 500)
    counts = dict(
        db.session.query(Message.conversation_id, db.func.count(Message.id))
        .join(Conversation).filter(Conversation.user_id == current_user.id)
        .group_by(Message.conversation_id).all()
    )
    convs = (Conversation.query.filter_by(user_id=current_user.id)
             .order_by(Conversation.updated_at.desc()).limit(limit).all())
    results = []
    for c in convs:
        if q and q not in c.title.lower() and not any(q in m.content.lower() for m in c.messages):
            continue
        results.append(c.to_summary(counts.get(c.id, 0)))
    return jsonify(conversations=results)


@bp.get("/conversations/<conversation_id>")
@login_required
def get_conversation(conversation_id: str):
    conv = _owned_conversation(conversation_id)
    return jsonify(conversation=conv.to_summary(len(conv.messages)),
                   messages=[m.to_dict() for m in conv.messages])


@bp.patch("/conversations/<conversation_id>")
@login_required
def rename_conversation(conversation_id: str):
    conv = _owned_conversation(conversation_id)
    title = " ".join(((request.get_json(silent=True) or {}).get("title") or "").split())[:80]
    if not title:
        return jsonify(error="invalid", message="Title cannot be empty."), 400
    conv.title = title
    db.session.commit()
    return jsonify(conversation=conv.to_summary())


@bp.delete("/conversations/<conversation_id>")
@login_required
def delete_conversation(conversation_id: str):
    conv = _owned_conversation(conversation_id)
    db.session.delete(conv)
    db.session.commit()
    audit("conversation.deleted", current_user.id)
    return jsonify(deleted=True)


@bp.get("/me/stats")
@login_required
def my_stats():
    return jsonify(usage_stats(current_user.id))


# ── Chat (streaming) ──────────────────────────────────────────────────────
@bp.post("/chat")
@login_required
@limiter.limit(lambda: current_app.config["CHAT_RATE_LIMIT"])
def chat():
    payload = request.get_json(silent=True) or {}
    message = (payload.get("message") or "").strip()
    max_chars = current_app.config["MAX_QUESTION_CHARS"]
    if not message:
        return jsonify(error="invalid", message="Please type a question."), 400
    if len(message) > max_chars:
        return jsonify(error="invalid", message=f"Questions are limited to {max_chars} characters."), 400

    try:
        rag = get_rag_service()
    except RagUnavailable as exc:
        log.error("RAG unavailable: %s", exc)
        return jsonify(error="unavailable", message=str(exc)), 503

    conv_id = payload.get("conversation_id")
    if conv_id:
        conv = _owned_conversation(conv_id)
        is_new = False
    else:
        conv = Conversation(user_id=current_user.id, title=_make_title(message))
        db.session.add(conv)
        is_new = True

    turns = current_app.config["HISTORY_TURNS"] * 2
    history = [{"role": m.role, "content": m.content} for m in conv.messages[-turns:]] if not is_new else []

    db.session.add(Message(conversation=conv, role="user", content=message))
    conv.updated_at = utcnow()
    db.session.commit()
    conv_id, conv_title = conv.id, conv.title

    def generate():
        yield _sse({"type": "conversation", "id": conv_id, "title": conv_title, "is_new": is_new})
        parts: list[str] = []
        meta: dict = {}
        done: dict | None = None
        try:
            for event in rag.answer(message, history):
                kind = event["type"]
                if kind == "meta":
                    meta = event
                elif kind == "token":
                    parts.append(event["text"])
                elif kind == "done":
                    done = event
                    event = {k: v for k, v in event.items() if k != "answer"}
                yield _sse(event)
        except Exception:
            log.exception("chat pipeline failed request_id=%s", request.headers.get("X-Request-ID"))
            yield _sse({"type": "error", "message": "Something went wrong while answering. Please try again."})
        finally:
            # Runs on completion *and* when the client presses Stop (GeneratorExit),
            # so partial answers are still kept in history.
            text = (done or {}).get("answer") or "".join(parts).strip()
            if text:
                usage = (done or {}).get("usage", {})
                db.session.add(Message(
                    conversation_id=conv_id, role="assistant", content=text,
                    sources_json=json.dumps(meta.get("sources", [])),
                    safety_notice=meta.get("safety_notice"),
                    route=(done or {}).get("route", "interrupted"),
                    cached=bool(meta.get("cached")),
                    prompt_tokens=usage.get("prompt_tokens", 0),
                    completion_tokens=usage.get("completion_tokens", 0),
                    latency_ms=(done or {}).get("latency_ms", 0),
                ))
                db.session.commit()

    return Response(
        stream_with_context(generate()),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )
