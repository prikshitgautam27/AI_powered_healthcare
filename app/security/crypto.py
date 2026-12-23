"""
Field-level encryption at rest.

Chat messages are health data. If the database file or a backup leaks, the
attacker should see ciphertext only. We use Fernet (AES-128-CBC + HMAC-SHA256,
authenticated encryption) through MultiFernet so keys can be rotated:

    DATA_ENCRYPTION_KEYS="new_key,old_key"   # new encrypts, both decrypt
    flask rotate-keys                        # re-encrypt every row
    DATA_ENCRYPTION_KEYS="new_key"           # retire the old key

The key lives in the environment / secret manager, never in the database.
"""
from __future__ import annotations

import base64
import hashlib
import re

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from flask import current_app
from sqlalchemy import Text
from sqlalchemy.types import TypeDecorator


class DecryptionError(RuntimeError):
    """Raised when stored ciphertext cannot be decrypted with any known key."""


_RANDOM_SECRET = re.compile(r"[A-Za-z0-9+/=_-]{32,}")


def _to_fernet_key(value: str) -> str:
    """Accept a Fernet key, or any long random secret from a host's "Generate" button.

    Fernet keys pass through (standard base64 is mapped to the url-safe alphabet).
    Other random strings of 32+ characters are hashed to a key, so the same secret
    always gives the same key. Anything else is returned as is and rejected later:
    placeholders and stray comments must not silently become keys.
    """
    candidate = value.replace("+", "-").replace("/", "_").rstrip("=") + "="
    try:
        if len(candidate) == 44 and len(base64.urlsafe_b64decode(candidate)) == 32:
            return candidate
    except ValueError:
        pass
    if _RANDOM_SECRET.fullmatch(value):
        digest = hashlib.sha256(b"mediquery-field-encryption-v1:" + value.encode()).digest()
        return base64.urlsafe_b64encode(digest).decode()
    return value


def parse_keys(raw: str | list[str] | None) -> list[str]:
    if not raw:
        return []
    if isinstance(raw, str):
        raw = raw.split(",")
    return [_to_fernet_key(k.strip()) for k in raw if k and k.strip()]


def generate_key() -> str:
    return Fernet.generate_key().decode()


class FieldCipher:
    def __init__(self, keys: list[str]):
        if not keys:
            raise ValueError("At least one data-encryption key is required.")
        try:
            self._fernet = MultiFernet([Fernet(k.encode()) for k in keys])
        except (ValueError, TypeError) as exc:
            raise ValueError(
                "DATA_ENCRYPTION_KEYS must be Fernet keys or random strings of 32+ characters. "
                "Generate one with: flask generate-keys"
            ) from exc

    def encrypt(self, plaintext: str) -> str:
        return self._fernet.encrypt(plaintext.encode("utf-8")).decode("ascii")

    def decrypt(self, token: str) -> str:
        try:
            return self._fernet.decrypt(token.encode("ascii")).decode("utf-8")
        except InvalidToken as exc:
            raise DecryptionError("Ciphertext could not be decrypted.") from exc

    def rotate(self, token: str) -> str:
        return self._fernet.rotate(token.encode("ascii")).decode("ascii")


def get_cipher() -> FieldCipher:
    return current_app.extensions["cipher"]


class EncryptedText(TypeDecorator):
    """A Text column that is transparently encrypted on write, decrypted on read."""

    impl = Text
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        return get_cipher().encrypt(str(value))

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        return get_cipher().decrypt(value)
