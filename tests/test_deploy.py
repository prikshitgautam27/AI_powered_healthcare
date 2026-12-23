"""Settings the hosting setup relies on."""
import base64

import pytest

from app.config import _database_url
from app.security.crypto import FieldCipher, generate_key, parse_keys


@pytest.mark.parametrize("url", ["postgres://u:p@h/db", "postgresql://u:p@h/db", "postgresql+psycopg://u:p@h/db"])
def test_database_url_names_the_driver(monkeypatch, url):
    monkeypatch.setenv("DATABASE_URL", url)
    assert _database_url() == "postgresql+psycopg://u:p@h/db"


def test_render_generated_key_is_a_valid_encryption_key():
    cipher = FieldCipher(parse_keys(base64.b64encode(b"\xfb\xff" * 16).decode()))  # contains '+' and '/'
    assert cipher.decrypt(cipher.encrypt("fever")) == "fever"


@pytest.mark.parametrize("secret", ["0123456789abcdef" * 2, "aB3" * 16, "f" * 64])
def test_host_generated_secrets_work_and_are_stable(secret):
    token = FieldCipher(parse_keys(secret)).encrypt("fever")
    assert FieldCipher(parse_keys(secret)).decrypt(token) == "fever"


def test_real_fernet_keys_are_unchanged():
    key = generate_key()
    assert parse_keys(key) == [key] == parse_keys(key.rstrip("="))


@pytest.mark.parametrize("bad", ["short", "# comma-separated; first key encrypts, all decrypt"])
def test_placeholders_are_still_rejected(bad):
    with pytest.raises(ValueError):
        FieldCipher(parse_keys(bad))
