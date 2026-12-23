"""Flask extension singletons (initialised in the app factory)."""
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_login import LoginManager, current_user
from flask_sqlalchemy import SQLAlchemy
from flask_wtf import CSRFProtect


def _rate_limit_key() -> str:
    """Limit per account when signed in, per client IP otherwise."""
    try:
        if current_user and current_user.is_authenticated:
            return f"user:{current_user.get_id()}"
    except Exception:  # pragma: no cover - outside request context
        pass
    return f"ip:{get_remote_address()}"


db = SQLAlchemy()
login_manager = LoginManager()
csrf = CSRFProtect()
limiter = Limiter(key_func=_rate_limit_key, default_limits=[])
