from app.extensions import db
from app.models import Message
from app.security.crypto import FieldCipher, generate_key
from app.security.passwords import hash_password, password_problems, verify_password
from app.security.pii import redact

from .conftest import ask


def test_argon2_hashes_are_salted_and_verifiable():
    h1, h2 = hash_password("CorrectHorse42"), hash_password("CorrectHorse42")
    assert h1 != h2 and h1.startswith("$argon2id$")
    assert verify_password(h1, "CorrectHorse42")
    assert not verify_password(h1, "wrong")
    assert not verify_password(None, "anything")


def test_password_policy():
    assert password_problems("short1")
    assert password_problems("admin123")
    assert password_problems("aliceIsGreat123", username="alice")
    assert password_problems("CorrectHorse42") == []


def test_cipher_round_trip_and_rotation():
    old, new = generate_key(), generate_key()
    token = FieldCipher([old]).encrypt("I have a fever")
    both = FieldCipher([new, old])
    assert both.decrypt(token) == "I have a fever"
    rotated = both.rotate(token)
    assert FieldCipher([new]).decrypt(rotated) == "I have a fever"


def test_messages_are_encrypted_at_rest(auth_client, app):
    ask(auth_client, "What are the symptoms of diabetes?")
    raw = db.session.execute(db.text("SELECT content FROM messages")).scalars().all()
    assert raw and all("diabetes" not in r.lower() for r in raw)
    assert Message.query.first().content  # decrypts transparently via the ORM


def test_pii_redaction():
    text, n = redact("Email me at ravi@example.com or call 9876543210, Aadhaar 2345 6789 0123, PAN ABCDE1234F")
    assert n == 4
    for secret in ("ravi@example.com", "9876543210", "2345 6789 0123", "ABCDE1234F"):
        assert secret not in text


def test_pii_never_reaches_llm(auth_client, fake_llm):
    ask(auth_client, "My email is ravi@example.com, what are diabetes symptoms?")
    sent = " ".join(m["content"] for m in fake_llm.last_messages)
    assert "ravi@example.com" not in sent and "[EMAIL]" in sent


def test_security_headers(client):
    res = client.get("/")
    assert "script-src 'self'" in res.headers["Content-Security-Policy"]
    assert res.headers["X-Frame-Options"] == "DENY"
    assert res.headers["Cache-Control"] == "no-store"
