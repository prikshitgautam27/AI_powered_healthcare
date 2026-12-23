"""
Centralised configuration.

Every value can be overridden with an environment variable, so the same image
runs locally, in CI and in production (12-factor style). Secrets are never
given defaults in production: the app refuses to boot without them.
"""
from __future__ import annotations

import os
from datetime import timedelta


def _bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _int(name: str, default: int) -> int:
    return int(os.environ.get(name, default))


def _float(name: str, default: float) -> float:
    return float(os.environ.get(name, default))


def _database_url() -> str | None:
    """Hosts hand out postgres:// or postgresql:// URLs; SQLAlchemy needs the driver named."""
    url = os.environ.get("DATABASE_URL") or None
    for prefix in ("postgres://", "postgresql://"):
        if url and url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


class BaseConfig:
    ENV_NAME = "base"

    # ── Secrets (validated in create_app) ──────────────────────────────
    SECRET_KEY = os.environ.get("SECRET_KEY")
    # Comma-separated Fernet keys. First key encrypts; all keys decrypt,
    # which is what makes zero-downtime key rotation possible.
    DATA_ENCRYPTION_KEYS = os.environ.get("DATA_ENCRYPTION_KEYS", "")

    # ── Database ───────────────────────────────────────────────────────
    # Unset → SQLite file in ./instance (resolved in the factory).
    SQLALCHEMY_DATABASE_URI = _database_url()
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True}

    # ── Sessions & cookies ─────────────────────────────────────────────
    SESSION_COOKIE_NAME = "mq_session"
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = _bool("SESSION_COOKIE_SECURE", True)
    PERMANENT_SESSION_LIFETIME = timedelta(hours=_int("SESSION_HOURS", 8))
    REMEMBER_COOKIE_DURATION = timedelta(days=7)
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SECURE = SESSION_COOKIE_SECURE
    WTF_CSRF_TIME_LIMIT = 8 * 3600
    MAX_CONTENT_LENGTH = 64 * 1024  # 64 KB request cap

    # ── Proxy / network ────────────────────────────────────────────────
    TRUSTED_PROXY_COUNT = _int("TRUSTED_PROXY_COUNT", 0)

    # ── Rate limiting ──────────────────────────────────────────────────
    RATELIMIT_ENABLED = _bool("RATELIMIT_ENABLED", True)
    RATELIMIT_STORAGE_URI = os.environ.get("REDIS_URL", "memory://")
    RATELIMIT_HEADERS_ENABLED = True
    CHAT_RATE_LIMIT = os.environ.get("CHAT_RATE_LIMIT", "15 per minute;300 per day")
    LOGIN_RATE_LIMIT = os.environ.get("LOGIN_RATE_LIMIT", "10 per minute")

    # ── Auth policy ────────────────────────────────────────────────────
    ALLOW_REGISTRATION = _bool("ALLOW_REGISTRATION", True)
    LOGIN_MAX_ATTEMPTS = _int("LOGIN_MAX_ATTEMPTS", 5)
    LOGIN_LOCKOUT_MINUTES = _int("LOGIN_LOCKOUT_MINUTES", 15)
    PASSWORD_MIN_LENGTH = _int("PASSWORD_MIN_LENGTH", 10)

    # ── RAG: retrieval ─────────────────────────────────────────────────
    VECTORSTORE_DIR = os.environ.get("VECTORSTORE_DIR", "vectorstore")
    EMBED_BACKEND = os.environ.get("EMBED_BACKEND", "sentence-transformers")
    EMBED_MODEL = os.environ.get("EMBED_MODEL", "sentence-transformers/all-MiniLM-L6-v2")
    RETRIEVAL_K = _int("RETRIEVAL_K", 4)
    RETRIEVAL_MIN_SCORE = _float("RETRIEVAL_MIN_SCORE", 0.30)

    # ── RAG: generation ────────────────────────────────────────────────
    LLM_PROVIDER = os.environ.get("LLM_PROVIDER", "groq")
    GROQ_API_KEY = os.environ.get("GROQ_API_KEY")
    GROQ_MODEL = os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b")
    # Reasoning models (gpt-oss) spend part of this budget on hidden reasoning.
    LLM_MAX_TOKENS = _int("LLM_MAX_TOKENS", 1500)
    LLM_REASONING_EFFORT = os.environ.get("LLM_REASONING_EFFORT", "low")
    LLM_TEMPERATURE = _float("LLM_TEMPERATURE", 0.2)
    LLM_TIMEOUT_SECONDS = _float("LLM_TIMEOUT_SECONDS", 30)
    HISTORY_TURNS = _int("HISTORY_TURNS", 3)  # user+assistant pairs sent to the LLM
    MAX_QUESTION_CHARS = _int("MAX_QUESTION_CHARS", 1500)

    # ── RAG: semantic cache ────────────────────────────────────────────
    CACHE_ENABLED = _bool("CACHE_ENABLED", True)
    CACHE_SIMILARITY_THRESHOLD = _float("CACHE_SIMILARITY_THRESHOLD", 0.92)
    CACHE_TTL_HOURS = _int("CACHE_TTL_HOURS", 24 * 7)

    # ── Safety copy (India defaults; change per deployment region) ─────
    EMERGENCY_NUMBER = os.environ.get("EMERGENCY_NUMBER", "112")
    CRISIS_LINE = os.environ.get("CRISIS_LINE", "Tele-MANAS on 14416 or 1-800-891-4416")

    RAG_EAGER_LOAD = _bool("RAG_EAGER_LOAD", False)
    LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO")


class DevelopmentConfig(BaseConfig):
    ENV_NAME = "development"
    DEBUG = True
    SESSION_COOKIE_SECURE = _bool("SESSION_COOKIE_SECURE", False)
    REMEMBER_COOKIE_SECURE = SESSION_COOKIE_SECURE


class TestingConfig(BaseConfig):
    ENV_NAME = "testing"
    TESTING = True
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    SESSION_COOKIE_SECURE = False
    REMEMBER_COOKIE_SECURE = False
    WTF_CSRF_ENABLED = False
    RATELIMIT_ENABLED = False
    PASSWORD_MIN_LENGTH = 10


class ProductionConfig(BaseConfig):
    ENV_NAME = "production"
    DEBUG = False


_CONFIGS = {
    "development": DevelopmentConfig,
    "testing": TestingConfig,
    "production": ProductionConfig,
}


def get_config(name: str | None):
    name = (name or os.environ.get("APP_ENV", "development")).lower()
    if name not in _CONFIGS:
        raise ValueError(f"Unknown APP_ENV '{name}'. Use one of {sorted(_CONFIGS)}")
    return _CONFIGS[name]
