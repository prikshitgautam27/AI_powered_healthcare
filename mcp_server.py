"""
MCP (Model Context Protocol) server: exposes MediQuery as tools any MCP client
(Claude Desktop, Cursor, an agent framework) can call.

    pip install -r requirements-mcp.txt
    python mcp_server.py            # stdio transport

Two tools, on purpose:
  * search_encyclopedia  → retrieval only. The calling agent reasons with its
                           *own* model, so MediQuery spends zero LLM tokens.
  * ask_mediquery        → the full cached RAG pipeline (cache → retrieve → LLM).

Claude Desktop config (claude_desktop_config.json):
  {"mcpServers": {"mediquery": {"command": "python", "args": ["/abs/path/mcp_server.py"],
                                 "env": {"APP_ENV": "production", "...": "..."}}}}
"""
from __future__ import annotations

from dotenv import load_dotenv

load_dotenv()

from mcp.server.fastmcp import FastMCP  # noqa: E402

from app import create_app  # noqa: E402
from app.rag.service import get_rag_service  # noqa: E402

flask_app = create_app()
mcp = FastMCP("mediquery")


@mcp.tool()
def search_encyclopedia(query: str, k: int = 4) -> list[dict]:
    """Semantic search over the Gale Encyclopedia of Medicine.

    Returns the k most relevant passages with source file, page number and
    cosine similarity score. Use this to ground your own answer with citations.
    """
    with flask_app.app_context():
        return get_rag_service(flask_app).search(query, k=max(1, min(k, 10)))


@mcp.tool()
def ask_mediquery(question: str) -> dict:
    """Ask MediQuery a medical question and get a cited answer.

    Answers are grounded only in the encyclopedia, served from a semantic cache
    when a similar question was answered before, and never constitute a diagnosis.
    """
    with flask_app.app_context():
        answer, meta, done = [], {}, {}
        for event in get_rag_service(flask_app).answer(question, []):
            if event["type"] == "token":
                answer.append(event["text"])
            elif event["type"] == "meta":
                meta = event
            elif event["type"] == "done":
                done = event
            elif event["type"] == "error":
                return {"error": event["message"]}
        return {
            "answer": "".join(answer),
            "sources": meta.get("sources", []),
            "cached": meta.get("cached", False),
            "safety_notice": meta.get("safety_notice"),
            "route": done.get("route"),
            "usage": done.get("usage"),
        }


if __name__ == "__main__":
    mcp.run()
