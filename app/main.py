from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.auth import router as auth_router
from app.api.organizations import router as org_router
from app.database import engine


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Schema is managed exclusively by Alembic (run before app start in Docker).
    # Nothing to do here on startup.
    yield
    await engine.dispose()


app = FastAPI(
    title="Multi-Tenant Organization Manager",
    description=(
        "A secure, async, multi-tenant backend built with FastAPI, "
        "SQLAlchemy 2.0 (async), PostgreSQL, JWT auth, and RBAC."
    ),
    version="1.0.0",
    lifespan=lifespan,
)

app.include_router(auth_router)
app.include_router(org_router)


@app.get("/health", tags=["Health"])
async def health_check() -> dict:
    return {"status": "ok"}
