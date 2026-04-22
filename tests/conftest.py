"""
Test configuration using testcontainers (real PostgreSQL) + pytest-asyncio.

Each test function gets a fresh database transaction that is rolled back
after the test, so tests remain isolated without recreating the schema.
"""
from __future__ import annotations

import asyncio
from typing import AsyncGenerator

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from testcontainers.postgres import PostgresContainer

from app.database import Base, get_db
from app.main import app

# ── Shared PostgreSQL container (one per session) ─────────────────────────────

@pytest.fixture(scope="session")
def postgres_container():
    with PostgresContainer("postgres:16-alpine") as pg:
        yield pg


@pytest.fixture(scope="session")
def db_url(postgres_container: PostgresContainer) -> str:
    # testcontainers returns a psycopg2 URL; we need asyncpg
    url: str = postgres_container.get_connection_url()
    return url.replace("psycopg2", "asyncpg").replace("postgresql://", "postgresql+asyncpg://")


# ── Engine & schema (one per session) ─────────────────────────────────────────

@pytest.fixture(scope="session")
def event_loop():
    """Override the default function-scoped event loop with a session-scoped one."""
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


from alembic import command
from alembic.config import Config

@pytest_asyncio.fixture(scope="session")
async def engine(db_url: str):
    _engine = create_async_engine(db_url, echo=False)

    # run migrations instead of create_all
    alembic_cfg = Config("alembic.ini")
    alembic_cfg.set_main_option("sqlalchemy.url", db_url)

    command.upgrade(alembic_cfg, "head")

    yield _engine

    await _engine.dispose()


# ── Per-test transaction rollback ──────────────────────────────────────────────

@pytest_asyncio.fixture
async def db_session(engine) -> AsyncGenerator[AsyncSession, None]:
    """
    Wraps each test in a transaction that is rolled back afterwards,
    giving perfect test isolation without recreating tables.
    """
    async with engine.connect() as conn:
        await conn.begin()
        session_factory = async_sessionmaker(
            bind=conn, class_=AsyncSession, expire_on_commit=False, autoflush=False
        )
        async with session_factory() as session:
            yield session
        await conn.rollback()


# ── FastAPI test client with overridden DB dependency ─────────────────────────

@pytest_asyncio.fixture
async def client(db_session: AsyncSession) -> AsyncGenerator[AsyncClient, None]:
    async def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as ac:
        yield ac
    app.dependency_overrides.clear()


# ── Convenience helpers ───────────────────────────────────────────────────────

async def register_user(client: AsyncClient, email: str, password: str, full_name: str) -> dict:
    resp = await client.post(
        "/auth/register",
        json={"email": email, "password": password, "full_name": full_name},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


async def login_user(client: AsyncClient, email: str, password: str) -> str:
    resp = await client.post(
        "/auth/login",
        json={"email": email, "password": password},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["access_token"]


def auth_headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}
