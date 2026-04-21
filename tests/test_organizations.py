"""
Tests for organization management:
  POST /organization
  POST /organization/{id}/user
  GET  /organizations/{id}/users
  GET  /organizations/{id}/users/search
  POST /organizations/{id}/item
  GET  /organizations/{id}/item
  GET  /organizations/{id}/audit-logs
"""
import pytest
from httpx import AsyncClient

from tests.conftest import auth_headers, login_user, register_user

pytestmark = pytest.mark.asyncio


# ── helpers ───────────────────────────────────────────────────────────────────

async def setup_org(client: AsyncClient, suffix: str = "") -> tuple[str, int]:
    """Register a user, create an org, return (admin_token, org_id)."""
    email = f"admin{suffix}@example.com"
    await register_user(client, email, "StrongPass1", f"Admin{suffix}")
    token = await login_user(client, email, "StrongPass1")
    resp = await client.post(
        "/organization",
        json={"org_name": f"Org{suffix}"},
        headers=auth_headers(token),
    )
    assert resp.status_code == 201, resp.text
    org_id = resp.json()["org_id"]
    return token, org_id


# ── Organization creation ─────────────────────────────────────────────────────

async def test_create_organization(client: AsyncClient):
    await register_user(client, "founder@example.com", "StrongPass1", "Founder")
    token = await login_user(client, "founder@example.com", "StrongPass1")

    resp = await client.post(
        "/organization",
        json={"org_name": "Electro Pi"},
        headers=auth_headers(token),
    )
    assert resp.status_code == 201
    assert "org_id" in resp.json()


async def test_create_org_requires_auth(client: AsyncClient):
    resp = await client.post("/organization", json={"org_name": "No Auth Org"})
    assert resp.status_code == 403


# ── Invite user ───────────────────────────────────────────────────────────────

async def test_invite_member(client: AsyncClient):
    admin_token, org_id = await setup_org(client, "_inv1")
    await register_user(client, "member_inv@example.com", "StrongPass1", "MemberInv")

    resp = await client.post(
        f"/organization/{org_id}/user",
        json={"email": "member_inv@example.com", "role": "member"},
        headers=auth_headers(admin_token),
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["role"] == "member"
    assert data["email"] == "member_inv@example.com"


async def test_invite_nonexistent_user(client: AsyncClient):
    admin_token, org_id = await setup_org(client, "_inv2")
    resp = await client.post(
        f"/organization/{org_id}/user",
        json={"email": "ghost@example.com", "role": "member"},
        headers=auth_headers(admin_token),
    )
    assert resp.status_code == 404


async def test_invite_duplicate_member(client: AsyncClient):
    admin_token, org_id = await setup_org(client, "_inv3")
    await register_user(client, "dup_member@example.com", "StrongPass1", "DupMember")

    await client.post(
        f"/organization/{org_id}/user",
        json={"email": "dup_member@example.com", "role": "member"},
        headers=auth_headers(admin_token),
    )
    resp = await client.post(
        f"/organization/{org_id}/user",
        json={"email": "dup_member@example.com", "role": "member"},
        headers=auth_headers(admin_token),
    )
    assert resp.status_code == 409


# ── List users (paginated) ────────────────────────────────────────────────────

async def test_list_members_admin(client: AsyncClient):
    admin_token, org_id = await setup_org(client, "_list1")
    await register_user(client, "m1@example.com", "StrongPass1", "M1")
    await client.post(
        f"/organization/{org_id}/user",
        json={"email": "m1@example.com", "role": "member"},
        headers=auth_headers(admin_token),
    )

    resp = await client.get(
        f"/organizations/{org_id}/users",
        headers=auth_headers(admin_token),
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] >= 2  # admin + member


async def test_list_members_pagination(client: AsyncClient):
    admin_token, org_id = await setup_org(client, "_pg")
    for i in range(5):
        await register_user(client, f"pg_user{i}@example.com", "StrongPass1", f"PgUser{i}")
        await client.post(
            f"/organization/{org_id}/user",
            json={"email": f"pg_user{i}@example.com", "role": "member"},
            headers=auth_headers(admin_token),
        )

    resp = await client.get(
        f"/organizations/{org_id}/users?limit=2&offset=0",
        headers=auth_headers(admin_token),
    )
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["items"]) == 2
    assert data["limit"] == 2


# ── Full-text search ──────────────────────────────────────────────────────────

async def test_fulltext_search(client: AsyncClient):
    admin_token, org_id = await setup_org(client, "_fts")
    await register_user(client, "searchable@example.com", "StrongPass1", "UniqueNameFTS")
    await client.post(
        f"/organization/{org_id}/user",
        json={"email": "searchable@example.com", "role": "member"},
        headers=auth_headers(admin_token),
    )

    resp = await client.get(
        f"/organizations/{org_id}/users/search?q=UniqueNameFTS",
        headers=auth_headers(admin_token),
    )
    assert resp.status_code == 200
    results = resp.json()
    assert len(results) >= 1
    assert any(r["email"] == "searchable@example.com" for r in results)


async def test_fulltext_search_no_results(client: AsyncClient):
    admin_token, org_id = await setup_org(client, "_fts2")
    resp = await client.get(
        f"/organizations/{org_id}/users/search?q=zzznomatch",
        headers=auth_headers(admin_token),
    )
    assert resp.status_code == 200
    assert resp.json() == []


# ── Items ─────────────────────────────────────────────────────────────────────

async def test_create_and_list_item(client: AsyncClient):
    admin_token, org_id = await setup_org(client, "_item1")

    resp = await client.post(
        f"/organizations/{org_id}/item",
        json={"item_details": {"name": "Widget", "qty": 10}},
        headers=auth_headers(admin_token),
    )
    assert resp.status_code == 201
    assert "item_id" in resp.json()

    list_resp = await client.get(
        f"/organizations/{org_id}/item",
        headers=auth_headers(admin_token),
    )
    assert list_resp.status_code == 200
    data = list_resp.json()
    assert data["total"] >= 1
    assert data["items"][0]["details"]["name"] == "Widget"


async def test_non_member_cannot_create_item(client: AsyncClient):
    _, org_id = await setup_org(client, "_item2")
    await register_user(client, "outsider_item@example.com", "StrongPass1", "Outsider")
    outsider_token = await login_user(client, "outsider_item@example.com", "StrongPass1")

    resp = await client.post(
        f"/organizations/{org_id}/item",
        json={"item_details": {"name": "Forbidden"}},
        headers=auth_headers(outsider_token),
    )
    assert resp.status_code == 403


# ── Audit logs ────────────────────────────────────────────────────────────────

async def test_audit_logs_populated(client: AsyncClient):
    admin_token, org_id = await setup_org(client, "_audit1")

    # Create an item to generate an audit entry
    await client.post(
        f"/organizations/{org_id}/item",
        json={"item_details": {"x": 1}},
        headers=auth_headers(admin_token),
    )

    resp = await client.get(
        f"/organizations/{org_id}/audit-logs",
        headers=auth_headers(admin_token),
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] >= 1
    actions = [entry["action"] for entry in data["items"]]
    assert any("created" in a for a in actions)
