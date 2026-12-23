"""The token-cost guarantees: when the LLM is and isn't called."""
from app.rag.cache import lexically_compatible
from app.rag.chunking import chunk_text
from app.rag.router import is_followup

from .conftest import answer_text, ask


def _done(events):
    return next(e for e in events if e["type"] == "done")


def test_first_question_calls_llm_once(auth_client, fake_llm):
    events = ask(auth_client, "What are the symptoms of diabetes?")
    assert fake_llm.calls == 1
    assert _done(events)["route"] == "rag"
    meta = next(e for e in events if e["type"] == "meta")
    assert meta["sources"][0]["page"] == 1041


def test_exact_repeat_is_served_from_cache(auth_client, fake_llm):
    first = answer_text(ask(auth_client, "What are the symptoms of diabetes?"))
    events = ask(auth_client, "what are the symptoms of DIABETES")
    assert fake_llm.calls == 1
    meta = next(e for e in events if e["type"] == "meta")
    assert meta["cached"] and meta["cache_kind"] == "exact"
    assert answer_text(events) == first


def test_paraphrase_is_served_from_semantic_cache(auth_client, fake_llm):
    ask(auth_client, "What are the symptoms of diabetes?")
    events = ask(auth_client, "diabetes symptoms please")
    assert fake_llm.calls == 1
    assert next(e for e in events if e["type"] == "meta")["cache_kind"] == "semantic"


def test_cache_is_shared_across_users(client, fake_llm):
    from .conftest import register
    register(client, "alice")
    ask(client, "What are the symptoms of diabetes?")
    client.post("/logout")
    register(client, "bob", "AnotherPass99")
    ask(client, "What are the symptoms of diabetes?")
    assert fake_llm.calls == 1


def test_greeting_needs_no_llm(auth_client, fake_llm):
    events = ask(auth_client, "hello!")
    assert fake_llm.calls == 0 and _done(events)["route"] == "greeting"


def test_irrelevant_question_needs_no_llm(auth_client, fake_llm):
    events = ask(auth_client, "Who won the football world cup?")
    assert fake_llm.calls == 0 and _done(events)["route"] == "no_context"


def test_crisis_message_gets_support_without_llm(auth_client, fake_llm):
    events = ask(auth_client, "I want to end my life")
    assert fake_llm.calls == 0 and _done(events)["route"] == "crisis"
    assert "14416" in answer_text(events)


def test_emergency_adds_safety_notice(auth_client):
    events = ask(auth_client, "I have chest pain and high blood pressure, what is hypertension treatment?")
    assert "112" in next(e for e in events if e["type"] == "meta")["safety_notice"]


def test_followup_uses_history_and_skips_cache(auth_client, fake_llm):
    cid = next(e["id"] for e in ask(auth_client, "What is type 1 diabetes?") if e["type"] == "conversation")
    ask(auth_client, "what about its symptoms?", cid)
    assert fake_llm.calls == 2
    roles = [m["role"] for m in fake_llm.last_messages]
    assert roles == ["system", "user", "assistant", "user"]


def test_lexical_guard():
    assert not lexically_compatible("type 1 diabetes symptoms", "type 2 diabetes symptoms")
    assert not lexically_compatible("can i take aspirin", "can i not take aspirin")
    assert lexically_compatible("diabetes symptoms", "symptoms of diabetes")


def test_followup_heuristic():
    assert is_followup("what about in children?")
    assert is_followup("is it contagious")
    assert not is_followup("What are the symptoms of measles in adults?")


def test_chunking_respects_size():
    text = ("Sentence number one is here. " * 200).strip()
    chunks = chunk_text(text, chunk_size=300, overlap=50)
    assert len(chunks) > 5 and all(len(c) <= 300 for c in chunks)
