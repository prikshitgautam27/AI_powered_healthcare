"""Authentication: registration, login with lockout, logout."""
from __future__ import annotations

import re
from datetime import timedelta
from urllib.parse import urlsplit

from flask import (Blueprint, current_app, flash, redirect, render_template, request,
                   session, url_for)
from flask_login import current_user, login_required, login_user, logout_user

from ..extensions import db, limiter
from ..models import User, utcnow
from ..security.audit import audit
from ..security.passwords import hash_password, needs_rehash, password_problems, verify_password

bp = Blueprint("auth", __name__)

USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,32}$")
GENERIC_LOGIN_ERROR = "Incorrect username or password."


def _safe_next(target: str | None) -> str:
    """Prevent open redirects: only allow same-site relative paths."""
    if target:
        parts = urlsplit(target)
        if not parts.scheme and not parts.netloc and target.startswith("/") and not target.startswith("//"):
            return target
    return url_for("chat.chat_home")


@bp.route("/register", methods=["GET", "POST"])
@limiter.limit(lambda: current_app.config["LOGIN_RATE_LIMIT"], methods=["POST"])
def register():
    if not current_app.config["ALLOW_REGISTRATION"]:
        flash("Registration is currently closed.", "error")
        return redirect(url_for("auth.login"))
    if current_user.is_authenticated:
        return redirect(url_for("chat.chat_home"))

    errors: list[str] = []
    username = ""
    if request.method == "POST":
        username = (request.form.get("username") or "").strip()
        password = request.form.get("password") or ""
        confirm = request.form.get("confirm") or ""

        if not USERNAME_RE.match(username):
            errors.append("Username must be 3–32 characters: letters, numbers, dot, dash or underscore.")
        errors += password_problems(password, username, current_app.config["PASSWORD_MIN_LENGTH"])
        if password != confirm:
            errors.append("Passwords do not match.")
        if not errors and User.query.filter(db.func.lower(User.username) == username.lower()).first():
            errors.append("That username is taken.")

        if not errors:
            user = User(username=username, password_hash=hash_password(password))
            db.session.add(user)
            db.session.commit()
            session.clear()  # prevent session fixation
            login_user(user)
            session.permanent = True
            audit("user.register", user.id)
            return redirect(url_for("chat.chat_home"))

    return render_template("auth/register.html", errors=errors, username=username,
                           min_length=current_app.config["PASSWORD_MIN_LENGTH"])


@bp.route("/login", methods=["GET", "POST"])
@limiter.limit(lambda: current_app.config["LOGIN_RATE_LIMIT"], methods=["POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("chat.chat_home"))

    error = None
    username = ""
    if request.method == "POST":
        username = (request.form.get("username") or "").strip()
        password = request.form.get("password") or ""
        user = User.query.filter(db.func.lower(User.username) == username.lower()).first()

        if user and user.is_locked():
            verify_password(None, password)  # keep timing uniform
            audit("auth.locked_attempt", user.id)
            error = "Too many failed attempts. Try again in a few minutes."
        elif not verify_password(user.password_hash if user else None, password):
            error = GENERIC_LOGIN_ERROR
            if user:
                user.failed_logins += 1
                if user.failed_logins >= current_app.config["LOGIN_MAX_ATTEMPTS"]:
                    user.locked_until = utcnow() + timedelta(minutes=current_app.config["LOGIN_LOCKOUT_MINUTES"])
                    user.failed_logins = 0
                    audit("auth.lockout", user.id)
                db.session.commit()
                audit("auth.login_failed", user.id)
        else:
            if needs_rehash(user.password_hash):
                user.password_hash = hash_password(password)
            user.failed_logins = 0
            user.locked_until = None
            user.last_login_at = utcnow()
            db.session.commit()
            session.clear()
            login_user(user, remember=bool(request.form.get("remember")))
            session.permanent = True
            audit("auth.login", user.id)
            return redirect(_safe_next(request.args.get("next")))

    return render_template("auth/login.html", error=error, username=username)


@bp.post("/logout")
@login_required
def logout():
    audit("auth.logout", current_user.id)
    logout_user()
    session.clear()
    flash("You have been signed out.", "info")
    return redirect(url_for("auth.login"))
