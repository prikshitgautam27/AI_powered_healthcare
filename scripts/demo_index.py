"""
Build a tiny offline demo index (no PDF, no model download, no API key), for
UI development and CI smoke tests:

    python -m scripts.demo_index
    EMBED_BACKEND=hashing LLM_PROVIDER=fake VECTORSTORE_DIR=vectorstore_demo flask --app wsgi run
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.rag.embeddings import HashingEmbedder  # noqa: E402
from app.rag.vector_store import Chunk, VectorStore  # noqa: E402

DEMO = [
    ("Diabetes mellitus symptoms include increased thirst, frequent urination, unexplained weight loss, fatigue, blurred vision and slow-healing sores. Type 2 diabetes may cause no symptoms for years.", 1041),
    ("Type 1 diabetes is an autoimmune condition in which the pancreas produces little or no insulin. It usually appears in childhood or adolescence and requires insulin therapy.", 1043),
    ("Hypertension (high blood pressure) is treated with lifestyle changes such as reducing salt, regular exercise and weight loss, together with medications including diuretics, ACE inhibitors and calcium-channel blockers.", 1802),
    ("Migraine headaches are recurrent, often one-sided throbbing headaches with nausea and sensitivity to light and sound. Triggers include stress, certain foods, hormonal changes and lack of sleep.", 2230),
    ("Influenza causes sudden fever, body aches, headache and fatigue. The common cold is milder, develops gradually and mainly affects the nose and throat.", 1950),
    ("Asthma is a chronic inflammatory disease of the airways causing wheezing, breathlessness, chest tightness and coughing. Inhaled corticosteroids reduce inflammation.", 330),
]


def main(out: str = "vectorstore_demo") -> None:
    e = HashingEmbedder()
    chunks = [Chunk(t, "demo-encyclopedia.pdf", p) for t, p in DEMO]
    VectorStore.build(chunks, e.embed([c.text for c in chunks]), e.model_name).save(out)
    print(f"Demo index written to {out}/")


if __name__ == "__main__":
    main(*sys.argv[1:])
