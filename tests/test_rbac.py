"""
RBAC enforcement tests:
  - Members cannot access Admin-only endpoints
  - Users from Org A cannot access data from Org B (organization isolation)
  - Members can only see their own items
"""
import pytest
from httpx import AsyncClient

from tests.conftest import auth_headers, login_user, register_user

pytestmark = pytest.mark.asyncio


# ── helpers ───────────────────────────────────────────────────────────────────

async def setup_org_with_member(
    client: AsyncClient, suffix: str
) -> tuple[str, str, int]:
    """Returns (admin_token, member_token, org_id)."""
    admin_email = f"rbac_admin{suffix}@example.com"
    member_email = f"rbac_member{suffix}@example.com"

    await register_user(client, admin_email, "StrongPass1", f"RBACAdmin{suffix}")
    await register_user(client, member_email, "StrongPass1", f"RBACMember{suffix}")

    admin_token = await login_user(client, admin_email, "StrongPass1")
    member_token = await login_user(client, member_email, "StrongPass1")

    resp = await client.post(
        "/organization",
        json={"org_name": f"RBACOrg{suffix}"},
        headers=auth_headers(admin_token),
    )
    org_id = resp.json()["org_id"]

    await client.post(
        f"/organization/{org_id}/user",
        json={"email": member_email, "role": "member"},
        headers=auth_headers(admin_token),
    )
    return admin_token, member_token, org_id


# ── Member cannot access Admin endpoints ──────────────────────────────────────

async def test_member_cannot_list_users(client: AsyncClient):
    _, member_token, org_id = await setup_org_with_member(client, "_lu")
    resp = await client.get(
        f"/organizations/{org_id}/users",
        headers=auth_headers(member_token),
    )
    assert resp.status_code == 403


async def test_member_cannot_invite_user(client: AsyncClient):
    _, member_token, org_id = await setup_org_with_member(client, "_iu")
    await register_user(client, "victim@example.com", "StrongPass1", "Victim")
    resp = await client.post(
        f"/organization/{org_id}/user",
        json={"email": "victim@example.com", "role": "member"},
        headers=auth_headers(member_token),
    )
    assert resp.status_code == 403


async def test_member_cannot_search_users(client: AsyncClient):
    _, member_token, org_id = await setup_org_with_member(client, "_su")
    resp = await client.get(
        f"/organizations/{org_id}/users/search?q=test",
        headers=auth_headers(member_token),
    )
    assert resp.status_code == 403


async def test_member_cannot_view_audit_logs(client: AsyncClient):
    _, member_token, org_id = await setup_org_with_member(client, "_al")
    resp = await client.get(
        f"/organizations/{org_id}/audit-logs",
        headers=auth_headers(member_token),
    )
    assert resp.status_code == 403


# ── Organization isolation ────────────────────────────────────────────────────

async def test_user_cannot_access_other_org(client: AsyncClient):
    """A user who is not a member of org B cannot see org B's members."""
    admin_a_token, _, org_a_id = await setup_org_with_member(client, "_iso1")
    admin_b_token, _, org_b_id = await setup_org_with_member(client, "_iso2")

    # Admin A tries to list members of Org B
    resp = await client.get(
        f"/organizations/{org_b_id}/users",
        headers=auth_headers(admin_a_token),
    )
    assert resp.status_code == 403


async def test_user_cannot_create_item_in_other_org(client: AsyncClient):
    admin_a_token, _, org_a_id = await setup_org_with_member(client, "_iso3")
    _, _, org_b_id = await setup_org_with_member(client, "_iso4")

    # Admin A tries to create item in Org B
    resp = await client.post(
        f"/organizations/{org_b_id}/item",
        json={"item_details": {"intruder": True}},
        headers=auth_headers(admin_a_token),
    )
    assert resp.status_code == 403


# ── Member sees only own items ────────────────────────────────────────────────

async def test_member_sees_only_own_items(client: AsyncClient):
    admin_token, member_token, org_id = await setup_org_with_member(client, "_own")

    # Admin creates an item
    await client.post(
        f"/organizations/{org_id}/item",
        json={"item_details": {"owner": "admin"}},
        headers=auth_headers(admin_token),
    )
    # Member creates an item
    await client.post(
        f"/organizations/{org_id}/item",
        json={"item_details": {"owner": "member"}},
        headers=auth_headers(member_token),
    )

    # Member lists items – should see ONLY their own
    resp = await client.get(
        f"/organizations/{org_id}/item",
        headers=auth_headers(member_token),
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] == 1
    assert data["items"][0]["details"]["owner"] == "member"


async def test_admin_sees_all_items(client: AsyncClient):
    admin_token, member_token, org_id = await setup_org_with_member(client, "_all")

    await client.post(
        f"/organizations/{org_id}/item",
        json={"item_details": {"owner": "admin"}},
        headers=auth_headers(admin_token),
    )
    await client.post(
        f"/organizations/{org_id}/item",
        json={"item_details": {"owner": "member"}},
        headers=auth_headers(member_token),
    )

    resp = await client.get(
        f"/organizations/{org_id}/item",
        headers=auth_headers(admin_token),
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] == 2
