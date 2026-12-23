"""Server-rendered pages: landing, chat workspace and account centre."""
from __future__ import annotations

import json
from flask import (Blueprint, Response, abort, current_app, flash, redirect, render_template,
                   request, url_for)
from flask_login import current_user, login_required, logout_user

from ..extensions import db
from ..models import Conversation, Message, iso, utcnow
from ..security.audit import audit
from ..security.passwords import hash_password, password_problems, verify_password

bp = Blueprint("chat", __name__)


@bp.get("/")
def index():
    if current_user.is_authenticated:
        return redirect(url_for("chat.chat_home"))
    return render_template("landing.html")


@bp.get("/chat")
@login_required
def chat_home():
    return render_template("chat.html", conversation_id="")


@bp.get("/chat/<conversation_id>")
@login_required
def chat_conversation(conversation_id: str):
    conv = db.session.get(Conversation, conversation_id)
    if not conv or conv.user_id != current_user.id:
        abort(404)  # 404, not 403: don't reveal that the ID exists
    return render_template("chat.html", conversation_id=conv.id)


def usage_stats(user_id: int) -> dict:
    q = (db.session.query(
            db.func.count(Message.id),
            db.func.coalesce(db.func.sum(db.case((Message.cached.is_(True), 1), else_=0)), 0),
            db.func.coalesce(db.func.sum(Message.prompt_tokens + Message.completion_tokens), 0),
            db.func.coalesce(db.func.sum(db.case((Message.route == "rag", 1), else_=0)), 0),
            db.func.coalesce(db.func.avg(Message.latency_ms), 0),
         )
         .join(Conversation)
         .filter(Conversation.user_id == user_id, Message.role == "assistant"))
    answers, cached, tokens, llm_calls, avg_latency = q.one()
    convs = Conversation.query.filter_by(user_id=user_id).count()
    return {
        "conversations": convs,
        "answers": int(answers),
        "llm_calls": int(llm_calls),
        "served_without_llm": int(answers) - int(llm_calls),
        "cache_hits": int(cached),
        "tokens_used": int(tokens),
        "avg_latency_ms": int(avg_latency or 0),
    }


@bp.get("/account")
@login_required
def account():
    return render_template("account.html", stats=usage_stats(current_user.id),
                           min_length=current_app.config["PASSWORD_MIN_LENGTH"])


@bp.post("/account/password")
@login_required
def change_password():
    current = request.form.get("current_password") or ""
    new = request.form.get("new_password") or ""
    if not verify_password(current_user.password_hash, current):
        flash("Current password is incorrect.", "error")
        return redirect(url_for("chat.account"))
    problems = password_problems(new, current_user.username, current_app.config["PASSWORD_MIN_LENGTH"])
    if new != (request.form.get("confirm") or ""):
        problems.append("New passwords do not match.")
    if problems:
        for p in problems:
            flash(p, "error")
        return redirect(url_for("chat.account"))
    current_user.password_hash = hash_password(new)
    current_user.session_version += 1  # signs out every other device
    db.session.commit()
    audit("user.password_changed", current_user.id)
    logout_user()
    flash("Password updated. Please sign in again.", "info")
    return redirect(url_for("auth.login"))


@bp.get("/account/export")
@login_required
def export_data():
    """Data portability: everything we hold about the user, decrypted, as JSON."""
    convs = Conversation.query.filter_by(user_id=current_user.id).order_by(Conversation.created_at).all()
    payload = {
        "exported_at": iso(utcnow()),
        "user": {"username": current_user.username, "created_at": iso(current_user.created_at)},
        "conversations": [
            {**c.to_summary(len(c.messages)), "messages": [m.to_dict() for m in c.messages]} for c in convs
        ],
    }
    audit("user.export", current_user.id)
    return Response(
        json.dumps(payload, indent=2, ensure_ascii=False),
        mimetype="application/json",
        headers={"Content-Disposition": "attachment; filename=mediquery-export.json"},
    )


@bp.post("/account/clear-history")
@login_required
def clear_history():
    n = 0
    for conv in Conversation.query.filter_by(user_id=current_user.id).all():
        db.session.delete(conv)
        n += 1
    db.session.commit()
    audit("user.history_cleared", current_user.id, f"conversations={n}")
    flash(f"Deleted {n} conversation{'s' if n != 1 else ''}.", "info")
    return redirect(url_for("chat.account"))


@bp.post("/account/delete")
@login_required
def delete_account():
    if not verify_password(current_user.password_hash, request.form.get("password") or ""):
        flash("Password is incorrect; account not deleted.", "error")
        return redirect(url_for("chat.account"))
    user = current_user._get_current_object()
    uid = user.id
    logout_user()
    db.session.delete(user)  # cascades to conversations and messages
    db.session.commit()
    audit("user.deleted", uid)
    flash("Your account and all its data have been permanently deleted.", "info")
    return redirect(url_for("auth.login"))
