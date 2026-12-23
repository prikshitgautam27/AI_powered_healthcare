"""MediQuery application factory."""
from __future__ import annotations

import json
import logging
import secrets
import sys
from pathlib import Path

from flask import Flask, jsonify, render_template, request
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.middleware.proxy_fix import ProxyFix

from .config import get_config
from .extensions import csrf, db, limiter, login_manager
from .security.crypto import FieldCipher, generate_key, parse_keys
from .security.headers import register_security_headers

log = logging.getLogger("mediquery")


def create_app(config_name: str | None = None, **overrides) -> Flask:
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_object(get_config(config_name))
    app.config.update(overrides)
    Path(app.instance_path).mkdir(parents=True, exist_ok=True)

    _configure_logging(app)
    _resolve_secrets(app)

    if not app.config.get("SQLALCHEMY_DATABASE_URI"):
        app.config["SQLALCHEMY_DATABASE_URI"] = f"sqlite:///{Path(app.instance_path) / 'mediquery.db'}"

    if app.config["TRUSTED_PROXY_COUNT"]:
        n = app.config["TRUSTED_PROXY_COUNT"]
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=n, x_proto=n, x_host=n)

    app.extensions["cipher"] = FieldCipher(parse_keys(app.config["DATA_ENCRYPTION_KEYS"]))

    db.init_app(app)
    csrf.init_app(app)
    limiter.init_app(app)
    login_manager.init_app(app)
    login_manager.login_view = "auth.login"
    login_manager.login_message = "Please sign in to continue."
    login_manager.session_protection = "strong"

    from . import models  # noqa: F401  (register tables)
    from .api.routes import bp as api_bp
    from .auth.routes import bp as auth_bp
    from .chat.routes import bp as chat_bp
    from .cli import register_cli

    app.register_blueprint(auth_bp)
    app.register_blueprint(chat_bp)
    app.register_blueprint(api_bp)
    register_security_headers(app)
    _register_error_handlers(app)
    register_cli(app)

    @login_manager.user_loader
    def _load_user(session_id: str):
        try:
            user_id, version = (int(x) for x in session_id.split(":", 1))
        except (ValueError, AttributeError):
            return None
        user = db.session.get(models.User, user_id)
        return user if user and user.session_version == version else None

    with app.app_context():
        # Use Alembic migrations once the schema starts evolving.
        try:
            db.create_all()
        except SQLAlchemyError:  # two workers booting on an empty database can race
            db.session.rollback()
            db.create_all()

    if app.config.get("RAG_EAGER_LOAD"):
        from .rag.service import get_rag_service
        with app.app_context():
            try:
                get_rag_service(app)
            except Exception:
                log.exception("RAG eager load failed; will retry on first request")

    return app


def _configure_logging(app: Flask) -> None:
    # stderr keeps stdout clean for the MCP stdio transport.
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger("mediquery")
    root.handlers[:] = [handler]
    root.setLevel(app.config.get("LOG_LEVEL", "INFO"))
    root.propagate = False


def _resolve_secrets(app: Flask) -> None:
    """Production must provide secrets. Dev gets stable, auto-generated ones."""
    missing = [k for k in ("SECRET_KEY", "DATA_ENCRYPTION_KEYS") if not app.config.get(k)]
    if not missing:
        return
    env = app.config["ENV_NAME"]
    if env == "production":
        raise RuntimeError(
            f"Missing required secrets: {', '.join(missing)}. Run `flask generate-keys` and set them "
            "in your secret manager or environment."
        )
    if env == "testing":
        app.config["SECRET_KEY"] = app.config["SECRET_KEY"] or secrets.token_hex(32)
        app.config["DATA_ENCRYPTION_KEYS"] = app.config["DATA_ENCRYPTION_KEYS"] or generate_key()
        return

    path = Path(app.instance_path) / "dev-secrets.json"
    stored = json.loads(path.read_text()) if path.exists() else {}
    stored.setdefault("SECRET_KEY", secrets.token_hex(32))
    stored.setdefault("DATA_ENCRYPTION_KEYS", generate_key())
    path.write_text(json.dumps(stored, indent=2))
    path.chmod(0o600)
    for key in missing:
        app.config[key] = stored[key]
    log.warning("Using development secrets from %s. Never use these in production.", path)


def _wants_json() -> bool:
    return request.path.startswith("/api/") or request.accept_mimetypes.best == "application/json"


def _register_error_handlers(app: Flask) -> None:
    def handler(code: int, title: str, message: str):
        def _handle(err):
            if _wants_json():
                return jsonify(error=title, message=message), code
            return render_template("errors/error.html", code=code, title=title, message=message), code
        return _handle

    app.register_error_handler(400, handler(400, "Bad request", "The request could not be understood."))
    app.register_error_handler(403, handler(403, "Forbidden", "You do not have access to this resource."))
    app.register_error_handler(404, handler(404, "Not found", "We couldn't find what you were looking for."))
    app.register_error_handler(413, handler(413, "Too large", "That request is too large."))
    app.register_error_handler(429, handler(429, "Slow down", "Too many requests. Please wait a moment and try again."))

    @app.errorhandler(500)
    def _server_error(err):
        log.exception("unhandled error")
        db.session.rollback()
        return handler(500, "Something went wrong", "An unexpected error occurred. Please try again.")(err)

    from flask_wtf.csrf import CSRFError

    @app.errorhandler(CSRFError)
    def _csrf(err):
        return handler(400, "Session expired", "Your session token expired. Refresh the page and try again.")(err)
