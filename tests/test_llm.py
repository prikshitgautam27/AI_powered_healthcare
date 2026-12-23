"""Provider behaviour and shipped configuration."""
from pathlib import Path

from dotenv import dotenv_values

from app import create_app
from app.rag.llm import FakeLLM

from .conftest import ask


def test_env_example_boots_as_is(tmp_path):
    """Regression: inline comments after empty values were parsed as the key."""
    values = dotenv_values(Path(__file__).parent.parent / ".env.example")
    assert values["SECRET_KEY"] == "" and values["DATA_ENCRYPTION_KEYS"] == ""
    assert not any("#" in v for v in values.values())
    assert create_app("testing", DATA_ENCRYPTION_KEYS=values["DATA_ENCRYPTION_KEYS"])


def test_default_model_is_not_a_retired_one(app):
    assert app.config["GROQ_MODEL"] not in {"llama-3.1-8b-instant", "llama-3.3-70b-versatile"}


def test_empty_completion_is_an_error_and_not_cached(auth_client, app):
    app.extensions["rag"].llm = FakeLLM(reply="")
    events = ask(auth_client, "What are the symptoms of diabetes?")
    assert events[-1]["type"] == "error"
    app.extensions["rag"].llm = good = FakeLLM()
    ask(auth_client, "What are the symptoms of diabetes?")
    assert good.calls == 1
