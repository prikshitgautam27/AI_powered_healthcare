"""
Password hashing with Argon2id (winner of the Password Hashing Competition,
OWASP's first recommendation). Each hash carries its own random salt and cost
parameters, so identical passwords never produce identical hashes, and costs
can be raised later with transparent re-hashing on login.

The old users.json stored unsalted SHA-256, which a GPU cracks in seconds and
which a lookup table reverses instantly for common passwords.
"""
from __future__ import annotations

import re

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

_hasher = PasswordHasher()  # argon2id, library-maintained secure defaults

# A dummy hash used to equalise timing when a username does not exist,
# so attackers cannot enumerate accounts by measuring response time.
_DUMMY_HASH = _hasher.hash("timing-equaliser-not-a-real-password")

_COMMON = {
    "password", "password1", "password123", "123456789", "1234567890", "qwerty123",
    "admin123", "demo123", "iloveyou", "welcome123", "letmein123", "abc123456",
}


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(stored_hash: str | None, password: str) -> bool:
    try:
        return _hasher.verify(stored_hash or _DUMMY_HASH, password) and stored_hash is not None
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def needs_rehash(stored_hash: str) -> bool:
    try:
        return _hasher.check_needs_rehash(stored_hash)
    except InvalidHashError:
        return True


def password_problems(password: str, username: str = "", min_length: int = 10) -> list[str]:
    """Return human-readable policy violations (empty list = acceptable)."""
    problems = []
    if len(password) < min_length:
        problems.append(f"Use at least {min_length} characters.")
    if len(password) > 128:
        problems.append("Use at most 128 characters.")
    if not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
        problems.append("Include at least one letter and one number.")
    if password.lower() in _COMMON:
        problems.append("That password is too common.")
    if username and username.lower() in password.lower():
        problems.append("Do not include your username in the password.")
    return problems
