import json

import pytest

from app import create_app
from app.extensions import db
from app.rag.cache import SemanticCache
from app.rag.embeddings import HashingEmbedder
from app.rag.llm import FakeLLM
from app.rag.pipeline import RagService, RagSettings
from app.rag.vector_store import Chunk, VectorStore

CORPUS = [
    Chunk("Diabetes mellitus symptoms include increased thirst, frequent urination, fatigue and blurred vision.", "gale.pdf", 1041),
    Chunk("Type 1 diabetes is an autoimmune disease in which the pancreas makes little or no insulin.", "gale.pdf", 1043),
    Chunk("Hypertension, or high blood pressure, is treated with lifestyle changes and medications such as diuretics.", "gale.pdf", 1802),
    Chunk("Migraine headaches are recurrent throbbing headaches often accompanied by nausea and sensitivity to light.", "gale.pdf", 2230),
    Chunk("Influenza symptoms include fever, body aches and fatigue; the common cold is milder.", "gale.pdf", 1950),
]


def _build_service(app, tmp_path, llm):
    embedder = HashingEmbedder()
    store = VectorStore.build(CORPUS, embedder.embed([c.text for c in CORPUS]), embedder.model_name)
    store.save(tmp_path / "vs")
    store = VectorStore.load(tmp_path / "vs", expected_model=embedder.model_name)
    cache = SemanticCache(embedder.dim, "test-corpus", threshold=0.92, ttl_hours=24)
    settings = RagSettings(retrieval_k=3, min_score=0.2)
    return RagService(embedder=embedder, store=store, llm=llm, cache=cache, settings=settings)


@pytest.fixture
def fake_llm():
    return FakeLLM()


@pytest.fixture
def app(tmp_path, fake_llm):
    app = create_app("testing")
    with app.app_context():
        app.extensions["rag"] = _build_service(app, tmp_path, fake_llm)
        yield app
        db.session.remove()
        db.drop_all()


@pytest.fixture
def client(app):
    return app.test_client()


def register(client, username="alice", password="CorrectHorse42"):
    return client.post("/register", data={"username": username, "password": password, "confirm": password})


@pytest.fixture
def auth_client(client):
    register(client)
    return client


def ask(client, message, conversation_id=None):
    """POST to the streaming endpoint and parse SSE frames into dicts."""
    res = client.post("/api/chat", json={"message": message, "conversation_id": conversation_id})
    assert res.status_code == 200, res.get_data(as_text=True)
    events = [json.loads(line[6:]) for line in res.get_data(as_text=True).split("\n\n") if line.startswith("data: ")]
    return events


def answer_text(events):
    return "".join(e["text"] for e in events if e["type"] == "token")
