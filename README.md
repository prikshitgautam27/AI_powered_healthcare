# MediQuery: Secure, Cost-Aware Medical RAG Assistant

> Retrieval-augmented question answering over the **Gale Encyclopedia of Medicine**, with private accounts, encrypted searchable chat history, and a cache-first agent pipeline that answers many questions **without calling the LLM at all**.

![Python](https://img.shields.io/badge/python-3.11%2B-1B4332) ![Flask](https://img.shields.io/badge/flask-3.x-2D6A4F) ![FAISS](https://img.shields.io/badge/vector%20db-FAISS-40916C) ![Tests](https://img.shields.io/badge/tests-44%20passing-95D5B2)

**Live demo:** https://ai-powered-healthcare-ydmh.onrender.com (free hosting: the first load can take about a minute)

MediQuery started as a Streamlit prototype. Version 2 is a rebuild aimed at production. It closes three gaps in the prototype: **user-data security**, **chat-history retrieval**, and **repeated LLM calls that drive up token cost**.

| Gap in v1 | What v2 does |
|---|---|
| No data security: unsalted SHA-256 passwords in `users.json`, pickle-based index loading, no CSRF, no rate limits | Argon2id hashing, Fernet encryption at rest, PII redaction before any third-party call, CSRF, strict CSP, rate limiting, lockout, audit log, a pickle-free index with checksums |
| No chat history | Per-user conversations saved (encrypted). Users can list, search, reopen, rename, delete, export to JSON and delete their account |
| Every message hit the LLM | Deterministic agent router + two-tier semantic cache + relevance gate + a single embedding per query. Greetings, repeats, paraphrases and off-topic questions cost **0 LLM tokens** |

---

## Architecture

```mermaid
flowchart LR
    U[Browser<br/>Flask UI · SSE streaming] -->|session cookie + CSRF| API[Flask API<br/>auth · rate limits · CSP]
    API --> DB[(SQL DB<br/>users · encrypted conversations<br/>encrypted cache · audit)]
    API --> O{Agent orchestrator}

    O -->|1. plan| R[Intent router<br/>regex, no LLM]
    R -->|greeting / crisis| C1[Canned reply<br/>0 tokens]
    O -->|2. redact PII| P[PII redactor]
    O -->|3. exact hash| X[Exact cache]
    O -->|4. embed once| E[MiniLM embedder]
    E --> S[Semantic cache<br/>FAISS cosine ≥ 0.92<br/>+ lexical guard]
    E --> V[FAISS index<br/>pickle-free, checksummed]
    V -->|5. relevance gate| G{score ≥ 0.30?}
    G -->|no| C2[“Not in encyclopedia”<br/>0 tokens]
    G -->|yes| L[Groq LLM<br/>1 streamed call]
    L -->|6. learn| S

    MCP[MCP server<br/>search_encyclopedia · ask_mediquery] --> O
```

### Request lifecycle (what happens when a user asks a question)

| Step | Component | LLM calls | Notes |
|---|---|---|---|
| 1 | **Router** (`rag/router.py`) | 0 | Greetings, thanks, "who are you" → canned replies. First-person crisis language → support message with Tele-MANAS (14416). Emergency phrases → safety banner, then the normal answer |
| 2 | **PII redaction** (`security/pii.py`) | 0 | Email, phone, Aadhaar, PAN, card numbers, IPs → `[EMAIL]` etc. The user's own history keeps the original text (encrypted) |
| 3 | **Exact cache** | 0 | SHA-256 of the normalised question. No embedding is computed |
| 4 | **Embed once** | 0 | One vector, reused for both the semantic cache *and* the FAISS search |
| 5 | **Semantic cache** (`rag/cache.py`) | 0 | Cosine ≥ 0.92 **and** a lexical guard (numbers and negations must match: *type 1* ≠ *type 2*, *take* ≠ *not take*) |
| 6 | **Retrieve + relevance gate** | 0 | If no passage clears `RETRIEVAL_MIN_SCORE`, reply "not found" instead of paying for an LLM to say so |
| 7 | **Generate** (`rag/llm.py`) | **1** | Streamed via SSE. Context passages are numbered for `[n]` citations, and history is trimmed to the last *N* turns |
| 8 | **Learn** | 0 | Standalone answers are written to the cache. Follow-ups (which depend on history) are never cached |

**Follow-up questions** ("what about in children?") are detected heuristically. Retrieval runs on *previous question + follow-up*, which makes it history-aware **without** the extra "condense the question" LLM call most LangChain tutorials add.

### Why a deterministic agent instead of an LLM-planned agent loop?

An LLM-driven planner (ReAct, function calling and so on) pays for at least one extra LLM call **on every message** just to decide what to do. This assistant has one knowledge source and a small set of predictable intents, so a rule-based planner makes the same decisions in microseconds for free. The design keeps the *agent structure* (plan → tools → reflect → learn) and spends LLM tokens only on writing the answer. If the tool set grows (drug-interaction API, appointment booking, and so on), the router is the single place where an LLM planner would slot in.

### Where MCP fits

`mcp_server.py` exposes MediQuery over the **Model Context Protocol**, so Claude Desktop, Cursor or any MCP-capable agent can use it as a tool:

- `search_encyclopedia(query, k)` does **retrieval only**. The calling agent writes the answer with *its own* model, so MediQuery spends **zero** generation tokens.
- `ask_mediquery(question)` runs the full cached pipeline.

On its own, MCP is an integration protocol, not a cost optimisation. The savings come from the cache, the router and the relevance gate. MCP lets other agents reuse those savings.

---

## Security model

| Threat | Control | Where |
|---|---|---|
| Password database leak | **Argon2id** (salted, memory-hard), transparent re-hash when parameters change, policy (10+ chars, letter + digit, common-password list, no username) | `security/passwords.py` |
| DB file or backup leak | **Field-level encryption at rest** (Fernet: AES-128-CBC + HMAC-SHA256) for message text, titles, sources and cache entries. Keys live in env/secret manager, never in the DB | `security/crypto.py`, `models.py` |
| Key compromise | `MultiFernet` **key rotation**: prepend a new key, run `flask rotate-keys`, then retire the old one | `cli.py` |
| Sharing health data with third parties | **PII redaction** before the LLM call and before the shared cache | `security/pii.py` |
| Brute force / credential stuffing | Per-IP **rate limit** on login, **account lockout** after 5 failures, constant-time responses for unknown users (dummy hash) | `auth/routes.py` |
| Username enumeration | Identical error message and timing for "no such user" and "wrong password" | `auth/routes.py` |
| Session hijack / fixation | HttpOnly + Secure + SameSite cookies, session cleared at login, Flask-Login "strong" protection, `session_version` invalidates **all** sessions on password change | `config.py`, `models.py` |
| CSRF | Flask-WTF CSRF on every form and on JSON calls (`X-CSRFToken` header) | `extensions.py`, `chat.js` |
| XSS (including from model output) | **Strict CSP** (`script-src 'self'`, no inline JS or style attributes). Model output is HTML-escaped before a whitelist Markdown renderer runs | `security/headers.py`, `markdown.js` |
| IDOR (reading another user's chat) | Every lookup is scoped to `current_user`. Foreign IDs return **404**, not 403 | `api/routes.py` |
| Prompt injection via retrieved text | Context is wrapped in `<context>` and the system prompt declares it data, not instructions. Prompts are versioned | `rag/prompts.py` |
| Remote code execution via the index file | v1 used `allow_dangerous_deserialization=True` (pickle). v2 stores FAISS binary + JSONL and **verifies SHA-256 checksums** before loading | `rag/vector_store.py` |
| Abuse / cost blow-up | Per-user chat rate limit (`15/min; 300/day`), 1,500-character question cap, 64 KB request cap, `max_tokens` cap | `config.py` |
| Open redirect | `next=` only accepts same-site relative paths | `auth/routes.py` |
| Clickjacking / sniffing / caching | `X-Frame-Options: DENY`, `nosniff`, HSTS, `Cache-Control: no-store` on every non-static response | `security/headers.py` |
| Accountability | Audit log for logins, failures, lockouts, exports and deletions. IPs stored as **keyed HMACs**, not raw | `security/audit.py` |
| User rights (India's DPDP Act 2023, GDPR) | Self-service **export** (JSON), **delete history**, **delete account** (cascading) | `chat/routes.py` |

> **Upgrading from v1:** the old `users.json` used unsalted SHA-256 and is **not** part of v2. Treat any credentials it held as compromised.

---

## Project structure

```
mediquery/
├── app/
│   ├── __init__.py          # app factory, secrets validation, error handlers
│   ├── config.py            # 12-factor config (dev / testing / production)
│   ├── extensions.py        # db, login, CSRF, rate limiter
│   ├── models.py            # User, Conversation, Message, CacheEntry, AuditEvent
│   ├── cli.py               # generate-keys, create-user, rotate-keys, purge-cache
│   ├── security/            # crypto, passwords, pii, headers, audit
│   ├── auth/routes.py       # register, login (lockout), logout
│   ├── chat/routes.py       # pages, account centre, export, deletion
│   ├── api/routes.py        # history REST API + SSE /api/chat + health checks
│   ├── rag/
│   │   ├── router.py        # intent routing & follow-up detection (no LLM)
│   │   ├── cache.py         # exact + semantic cache with lexical guard
│   │   ├── pipeline.py      # the orchestrator (plan → act → reflect → learn)
│   │   ├── vector_store.py  # pickle-free FAISS store with integrity manifest
│   │   ├── embeddings.py    # sentence-transformers / ONNX / hashing back-ends
│   │   ├── llm.py           # provider interface, Groq streaming, fake LLM
│   │   ├── prompts.py       # versioned prompts
│   │   ├── chunking.py      # text cleaning + recursive splitter
│   │   └── service.py       # thread-safe lazy construction
│   ├── templates/           # landing, auth, chat, account, errors
│   └── static/              # css/app.css, js/{chat,markdown,ui,theme}.js
├── scripts/
│   ├── ingest.py            # PDF → per-page chunks → embeddings → vectorstore/
│   └── demo_index.py        # tiny offline index for UI work and CI
├── tests/                   # 44 tests: security, auth, history, pipeline, store
├── mcp_server.py            # MCP tools for external agents
├── wsgi.py                  # gunicorn / flask entry point
├── render.yaml · Dockerfile · docker-compose.yml · .github/workflows/ci.yml
└── requirements*.txt · .env.example
```

---

## Quick start

### 1. Install

```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
flask --app wsgi generate-keys     # paste both lines into .env
# add GROQ_API_KEY from https://console.groq.com
```

### 2. Build the index (once)

```bash
# put the Gale Encyclopedia PDF(s) in data/
python -m scripts.ingest
```

Chunks are now built **per page**, so every citation shows a real page number. An index from v1's `pdf_ingestion.py` is **not** compatible (that format was pickle-based), so rebuild it.

### 3. Run

```bash
flask --app wsgi run --debug                 # http://127.0.0.1:5000
# production-style:
gunicorn wsgi:app -k gthread -w 2 --threads 8 --timeout 120
```

### Offline demo (no PDF, no API key, no model download)

```bash
python -m scripts.demo_index
EMBED_BACKEND=hashing LLM_PROVIDER=fake VECTORSTORE_DIR=vectorstore_demo RETRIEVAL_MIN_SCORE=0.15 \
  flask --app wsgi run --debug
```

### Tests

```bash
pip install -r requirements-dev.txt
pytest          # 44 tests, ~6 s, no network
```

The tests prove the cost claims as well as the security ones. For example, `test_paraphrase_is_served_from_semantic_cache` asserts that the LLM call counter does not move, and `test_users_cannot_read_each_others_history` checks IDOR protection.

---

## Configuration

Every setting is an environment variable (see `.env.example`).

| Variable | Default | Purpose |
|---|---|---|
| `APP_ENV` | `development` | `production` refuses to start without secrets |
| `SECRET_KEY` | required in production | Session signing, HMAC for audit IPs |
| `DATA_ENCRYPTION_KEYS` | required in production | Comma-separated Fernet keys (first encrypts) |
| `DATABASE_URL` | SQLite in `instance/` | e.g. `postgresql+psycopg://…` |
| `REDIS_URL` | in-memory | Shared rate-limit storage across instances |
| `GROQ_API_KEY` / `GROQ_MODEL` | – / `openai/gpt-oss-120b` | LLM provider (check Groq's model list for current IDs) |
| `RETRIEVAL_K` / `RETRIEVAL_MIN_SCORE` | `4` / `0.30` | Passages per answer / relevance gate |
| `CACHE_SIMILARITY_THRESHOLD` | `0.92` | Higher means stricter reuse |
| `CACHE_TTL_HOURS` | `168` | Cache expiry |
| `HISTORY_TURNS` | `3` | Turn pairs sent to the LLM for context |
| `CHAT_RATE_LIMIT` | `15 per minute;300 per day` | Per-user quota |
| `EMERGENCY_NUMBER` / `CRISIS_LINE` | `112` / Tele-MANAS | Safety copy, per region |

**Changing LLM provider** (for example to Gemini or OpenAI): implement the three-line `LLMClient.stream()` interface in `rag/llm.py` and select it in `rag/service.py`. Cache entries are bound to the model name and prompt version, so they invalidate themselves when you switch.

---

## API

| Method | Path | Description |
|---|---|---|
| `POST` | `/api/chat` | `{message, conversation_id?}` → SSE stream of `conversation`, `meta` (sources, cache flags, safety notice), `token`, `done` (usage, latency) and `error` events |
| `GET` | `/api/conversations?q=` | List or search the user's conversations |
| `GET` | `/api/conversations/<id>` | Full message history with sources |
| `PATCH` | `/api/conversations/<id>` | Rename |
| `DELETE` | `/api/conversations/<id>` | Delete |
| `GET` | `/api/me/stats` | Usage: answers, LLM calls, cache hits, tokens, latency |
| `GET` | `/account/export` | Download all personal data as JSON |
| `GET` | `/api/health`, `/api/ready` | Liveness and readiness probes |

---

## Deployment

### Render (free plan, one click)

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/prikshitgautam27/AI_powered_healthcare)

`render.yaml` creates the web service and a PostgreSQL database, and generates the encryption secrets. Render asks for two values:

- `GROQ_API_KEY`: from https://console.groq.com
- `PDF_URL`: a direct download link to the encyclopedia PDF. The index is built from it while the image builds, so the PDF never needs to be in this repo.

The Docker image runs MiniLM on ONNX Runtime instead of PyTorch, which lets it fit in the free plan's 512 MB. Free services sleep after 15 minutes without traffic and take about a minute to wake. Free Render databases expire after 30 days: upgrade, or point `DATABASE_URL` at another PostgreSQL provider. **Back up `DATA_ENCRYPTION_KEYS`**: without it, stored chats cannot be decrypted.

### Self-hosted

`docker compose up --build` starts the app with PostgreSQL and Redis. Set `PDF_URL` in `.env`, or build `vectorstore/` first and mount it.

Production checklist: HTTPS in front (and `SESSION_COOKIE_SECURE=true`), `TRUSTED_PROXY_COUNT=1` behind a proxy, Postgres plus Redis, secrets in a secret manager, `vectorstore/` mounted read-only, `ALLOW_REGISTRATION=false` for private deployments.

---

## Scaling roadmap

| Area | Now | Next step |
|---|---|---|
| Schema changes | `db.create_all()` | Alembic / Flask-Migrate |
| Semantic cache | DB + per-worker FAISS mirror (incremental sync) | Redis vector search or pgvector, for one shared index |
| History search | Decrypts the user's own rows in the app tier | Encrypted search index (blind index / HMAC tokens), or a search service with per-tenant keys |
| PII | Regex patterns | Microsoft Presidio (NER for names and addresses) |
| Retrieval quality | Dense MiniLM | Hybrid BM25 + dense, a cross-encoder re-ranker, a RAGAS evaluation set |
| Observability | Structured logs + usage stats | OpenTelemetry traces, Prometheus metrics (cache hit rate, tokens/request, p95 latency) |
| Keys | Env vars | KMS envelope encryption (AWS KMS / GCP KMS / Vault) |

---

## Disclaimer

MediQuery provides general medical information from a reference encyclopedia. It is **not** a diagnostic tool and does not replace a qualified clinician. In an emergency in India, call **112**.
