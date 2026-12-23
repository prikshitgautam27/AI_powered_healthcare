"""
Build the vector store from PDFs.

    python -m scripts.ingest                       # data/*.pdf → vectorstore/
    python -m scripts.ingest --data-dir pdfs --out vectorstore --chunk-size 800

Improvements over the original pdf_ingestion.py:
  * Chunks are made per page, so every answer cites real page numbers.
  * Hyphenation and line wrapping from the PDF layout are cleaned up.
  * Output is pickle-free (FAISS binary + JSONL) with a SHA-256 manifest.
  * Duplicate chunks (running headers and footers) are dropped.
"""
from __future__ import annotations

import argparse
import hashlib
import logging
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.rag.chunking import chunk_text, clean_page_text  # noqa: E402
from app.rag.vector_store import Chunk, VectorStore  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("ingest")


def iter_pdf_chunks(pdf: Path, chunk_size: int, overlap: int):
    import fitz  # PyMuPDF

    with fitz.open(pdf) as doc:
        for page_no, page in enumerate(doc, 1):
            text = clean_page_text(page.get_text("text"))
            if len(text) < 80:
                continue
            for piece in chunk_text(text, chunk_size, overlap):
                yield Chunk(text=piece, source=pdf.name, page=page_no)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--data-dir", default="data")
    p.add_argument("--out", default=os.environ.get("VECTORSTORE_DIR", "vectorstore"))
    p.add_argument("--model", default=os.environ.get("EMBED_MODEL", "sentence-transformers/all-MiniLM-L6-v2"))
    p.add_argument("--chunk-size", type=int, default=800)
    p.add_argument("--overlap", type=int, default=120)
    args = p.parse_args()

    pdfs = sorted(Path(args.data_dir).glob("**/*.pdf"))
    if not pdfs:
        sys.exit(f"No PDFs found under '{args.data_dir}/'. Put the Gale Encyclopedia PDF there.")

    t0 = time.time()
    seen, chunks = set(), []
    for pdf in pdfs:
        before = len(chunks)
        for c in iter_pdf_chunks(pdf, args.chunk_size, args.overlap):
            digest = hashlib.sha1(c.text.encode()).hexdigest()
            if digest not in seen:
                seen.add(digest)
                chunks.append(c)
        log.info("%s → %d chunks", pdf.name, len(chunks) - before)

    from app.rag.embeddings import create_embedder
    log.info("Embedding %d chunks with %s …", len(chunks), args.model)
    embedder = create_embedder(os.environ.get("EMBED_BACKEND", "sentence-transformers"), args.model, threads=None)
    vectors = embedder.embed([c.text for c in chunks])

    store = VectorStore.build(chunks, vectors, embed_model=embedder.model_name)
    out = store.save(args.out)
    log.info("Saved %d vectors (dim %d) to %s/ in %.0fs. Corpus version %s",
             store.size, store.manifest["dim"], out, time.time() - t0, store.version)


if __name__ == "__main__":
    main()
