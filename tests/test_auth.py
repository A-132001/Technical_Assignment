"""
Tests for authentication endpoints:
  POST /auth/register
  POST /auth/login
"""
import pytest
from httpx import AsyncClient

from tests.conftest import auth_headers, login_user, register_user

pytestmark = pytest.mark.asyncio


async def test_register_success(client: AsyncClient):
    resp = await client.post(
        "/auth/register",
        json={
            "email": "alice@example.com",
            "password": "StrongPass1",
            "full_name": "Alice Smith",
        },
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["email"] == "alice@example.com"
    assert data["full_name"] == "Alice Smith"
    assert "hashed_password" not in data


async def test_register_duplicate_email(client: AsyncClient):
    payload = {
        "email": "dup@example.com",
        "password": "StrongPass1",
        "full_name": "Dup User",
    }
    await client.post("/auth/register", json=payload)
    resp = await client.post("/auth/register", json=payload)
    assert resp.status_code == 409


async def test_register_weak_password(client: AsyncClient):
    resp = await client.post(
        "/auth/register",
        json={"email": "weak@example.com", "password": "abc", "full_name": "Weak"},
    )
    assert resp.status_code == 422


async def test_login_success(client: AsyncClient):
    await register_user(client, "bob@example.com", "StrongPass1", "Bob")
    resp = await client.post(
        "/auth/login",
        json={"email": "bob@example.com", "password": "StrongPass1"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert "access_token" in data
    assert data["token_type"] == "bearer"


async def test_login_wrong_password(client: AsyncClient):
    await register_user(client, "carol@example.com", "StrongPass1", "Carol")
    resp = await client.post(
        "/auth/login",
        json={"email": "carol@example.com", "password": "WrongPass9"},
    )
    assert resp.status_code == 401


async def test_login_unknown_user(client: AsyncClient):
    resp = await client.post(
        "/auth/login",
        json={"email": "nobody@example.com", "password": "StrongPass1"},
    )
    assert resp.status_code == 401


async def test_protected_endpoint_requires_token(client: AsyncClient):
    resp = await client.get("/organizations/1/users")
    assert resp.status_code == 403


async def test_protected_endpoint_rejects_bad_token(client: AsyncClient):
    resp = await client.get(
        "/organizations/1/users",
        headers={"Authorization": "Bearer this.is.not.valid"},
    )
    assert resp.status_code == 401
