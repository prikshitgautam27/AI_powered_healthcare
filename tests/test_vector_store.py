import pytest

from app.rag.embeddings import HashingEmbedder
from app.rag.vector_store import Chunk, IntegrityError, VectorStore


def test_tampered_index_is_refused(tmp_path):
    e = HashingEmbedder()
    chunks = [Chunk("asthma inhaler airway", "x.pdf", 1), Chunk("fracture bone cast", "x.pdf", 2)]
    VectorStore.build(chunks, e.embed([c.text for c in chunks]), e.model_name).save(tmp_path)
    store = VectorStore.load(tmp_path)
    assert store.search(e.embed(["asthma"])[0], 1)[0].chunk.page == 1

    with open(tmp_path / "chunks.jsonl", "a") as f:
        f.write('{"text": "injected", "source": "evil", "page": 9}\n')
    with pytest.raises(IntegrityError):
        VectorStore.load(tmp_path)
