# Multi-Tenant Organization Manager

A secure, async, multi-tenant backend built with **FastAPI**, **SQLAlchemy 2.0 (async)**, **PostgreSQL**, **JWT authentication**, and **RBAC authorization**.

---

## Table of Contents

1. [Architecture Decisions](#architecture-decisions)
2. [Database Design](#database-design)
3. [API Reference](#api-reference)
4. [How to Run Locally](#how-to-run-locally)
5. [Running Tests](#running-tests)
6. [Environment Variables](#environment-variables)
7. [Design Trade-offs](#design-tradeoffs)

---

## Architecture Decisions

### Async-first

Every I/O operation (database queries, HTTP calls to the LLM) is fully async.  
`SQLAlchemy 2.0` with the `asyncpg` driver is used throughout — no sync fallback exists.

### Clean layered structure

```
app/
├── api/          ← HTTP routers (thin controllers)
├── core/         ← Security helpers + FastAPI dependency factories
├── models/       ← SQLAlchemy ORM models (single source of truth for schema)
├── schemas/      ← Pydantic request/response models
├── services/     ← Business logic (AI chatbot service)
└── config.py     ← Pydantic-settings (env → typed config)
```

### Dependency injection for RBAC

Instead of ad-hoc guards in each endpoint, three reusable FastAPI dependencies handle access control:

| Dependency | Effect |
|---|---|
| `get_current_user` | Validates JWT, returns `User` object |
| `get_membership` | Verifies user belongs to `org_id`, returns `Membership` |
| `require_admin` | Asserts `membership.role == admin` |

Combining these in endpoint signatures keeps each router small and declarative.

### PostgreSQL Full-Text Search

A `tsvector` column on `users` is maintained by a database trigger (defined in the Alembic migration).  
A **GIN index** on that column makes `plainto_tsquery` searches sub-millisecond even at scale.

### AI Chatbot

The chatbot service wraps the **OpenAI-compatible chat completions API**, making it trivial to swap providers (OpenAI, Gemini, Claude, Azure OpenAI) by changing three environment variables.  
Streaming is implemented via **Server-Sent Events** (`StreamingResponse`) and the provider's native streaming API.

---

## Database Design

```
┌─────────────┐       ┌──────────────────┐       ┌───────────────────┐
│    users    │       │   memberships    │       │  organizations    │
│─────────────│       │──────────────────│       │───────────────────│
│ id (PK)     │◄──┐   │ id (PK)          │   ┌──►│ id (PK)           │
│ email       │   └───│ user_id (FK)     │   │   │ name              │
│ full_name   │       │ org_id (FK)      │───┘   │ created_by (FK)   │
│ hashed_pass │       │ role (admin|mbr) │       │ created_at        │
│ is_active   │       │ created_at       │       └───────────────────┘
│ created_at  │       └──────────────────┘
│ search_vec  │◄── GIN index (tsvector)
└─────────────┘
       │
       ▼
┌─────────────┐       ┌───────────────────┐
│    items    │       │   audit_logs      │
│─────────────│       │───────────────────│
│ id (PK)     │       │ id (PK)           │
│ org_id (FK) │       │ org_id (FK)       │
│ user_id (FK)│       │ user_id (FK)      │
│ details     │       │ action            │
│ (JSONB)     │       │ details (JSONB)   │
│ created_at  │       │ created_at        │
└─────────────┘       └───────────────────┘
```

**Key constraints:**
- `memberships(user_id, org_id)` has a `UNIQUE` constraint — one membership per user per org.
- `items.details` and `audit_logs.details` use JSONB for flexible, schema-less payloads.
- `users.search_vector` is a stored `tsvector` column updated by a DB trigger on every insert/update.

---

## API Reference

All protected endpoints require `Authorization: Bearer <token>`.

### Auth

| Method | Path | Description |
|--------|------|-------------|
| `POST` | `/auth/register` | Register a new user |
| `POST` | `/auth/login` | Log in and receive a JWT |

### Organizations

| Method | Path | Role | Description |
|--------|------|------|-------------|
| `POST` | `/organization` | Any authenticated user | Create organization (creator becomes Admin) |
| `POST` | `/organization/{id}/user` | Admin | Invite a user by email |
| `GET` | `/organizations/{id}/users` | Admin | List members (paginated) |
| `GET` | `/organizations/{id}/users/search?q=…` | Admin | Full-text search members |
| `POST` | `/organizations/{id}/item` | Admin or Member | Create item |
| `GET` | `/organizations/{id}/item` | Admin or Member | List items (members see own only) |
| `GET` | `/organizations/{id}/audit-logs` | Admin | View audit log |
| `POST` | `/organizations/{id}/audit-logs/ask` | Admin | Ask AI about today's activity |

### Health

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/health` | Liveness check |

Interactive docs are available at **`http://localhost:8000/docs`** when the app is running.

---

## How to Run Locally

### Option 1 — Docker Compose (recommended)

```bash
# 1. Clone the repository and enter the directory
cd org-manager

# 2. (Optional) Set your LLM key for the chatbot feature
cp .env.example .env
# Edit .env and fill in OPENAI_API_KEY

# 3. Start everything
docker compose up --build

# The API is now available at http://localhost:8000
# Interactive docs: http://localhost:8000/docs
```

### Option 2 — Local Python

```bash
# Prerequisites: Python 3.11+, a running PostgreSQL 14+ instance

# 1. Create and activate a virtual environment
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate

# 2. Install dependencies
pip install -r requirements.txt

# 3. Configure environment
cp .env.example .env
# Edit .env with your DATABASE_URL and (optionally) OPENAI_API_KEY

# 4. Run Alembic migrations
alembic upgrade head

# 5. Start the server
uvicorn app.main:app --reload
```

---

## Running Tests

Tests use **pytest-asyncio** + **testcontainers** (spins up a real PostgreSQL container automatically — no manual setup needed).

```bash
pip install -r requirements.txt
pytest -v
```

Test coverage:
- `tests/test_auth.py` — registration, login, token validation
- `tests/test_organizations.py` — org creation, inviting users, pagination, FTS, items, audit logs
- `tests/test_rbac.py` — RBAC enforcement, organization isolation, member-only item visibility

---

## Environment Variables

| Variable | Default | Description |
|---|---|---|
| `DATABASE_URL` | `postgresql+asyncpg://postgres:password@localhost:5432/org_manager` | Async PostgreSQL DSN |
| `SECRET_KEY` | *(insecure default)* | JWT signing secret — **change in production** |
| `ALGORITHM` | `HS256` | JWT algorithm |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | `30` | JWT lifetime |
| `OPENAI_API_KEY` | *(empty)* | LLM API key (app works without it, returns mock responses) |
| `OPENAI_BASE_URL` | `https://api.openai.com/v1` | Swap for Gemini / Claude compatible endpoint |
| `OPENAI_MODEL` | `gpt-4o-mini` | Model name |

---

## Design Trade-offs

| Decision | Chosen approach | Alternative considered |
|---|---|---|
| **Primary keys** | Auto-increment integers | UUIDs — simpler for foreign keys and pagination; integers are fine for this scope |
| **Migrations** | Alembic (explicit migration files) | `Base.metadata.create_all` — explicit migrations are safer in production and support rollback |
| **Search vector maintenance** | DB trigger | Application-level update on every write — trigger is reliable even for bulk inserts or direct SQL |
| **Item details schema** | JSONB (schema-less) | Separate typed columns — JSONB matches the spec's open-ended key-value description and avoids schema churn |
| **LLM integration** | OpenAI-compatible client | Provider-specific SDK — the compatible client works with OpenAI, Gemini, Azure OpenAI, and Anthropic with zero code changes |
| **Streaming** | Server-Sent Events | WebSockets — SSE is simpler for unidirectional streaming and works with standard HTTP clients |
| **Test isolation** | Transactional rollback per test | Separate schema per test — rollback is faster and requires no extra infrastructure |
#   T e c h n i c a l _ A s s i g n m e n t  
 