"""Settings the hosting setup relies on."""
import base64

import pytest

from app.config import _database_url
from app.security.crypto import FieldCipher, parse_keys


@pytest.mark.parametrize("url", ["postgres://u:p@h/db", "postgresql://u:p@h/db", "postgresql+psycopg://u:p@h/db"])
def test_database_url_names_the_driver(monkeypatch, url):
    monkeypatch.setenv("DATABASE_URL", url)
    assert _database_url() == "postgresql+psycopg://u:p@h/db"


def test_render_generated_key_is_a_valid_encryption_key():
    cipher = FieldCipher(parse_keys(base64.b64encode(b"\xfb\xff" * 16).decode()))  # contains '+' and '/'
    assert cipher.decrypt(cipher.encrypt("fever")) == "fever"
