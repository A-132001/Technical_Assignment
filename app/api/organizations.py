"""
All organization-scoped routes:

  POST   /organization                          – create organization
  POST   /organization/{id}/user               – invite user (Admin)
  GET    /organizations/{id}/users             – list members (Admin, paginated)
  GET    /organizations/{id}/users/search      – full-text search (Admin)
  POST   /organizations/{id}/item              – create item (Admin + Member)
  GET    /organizations/{id}/item              – list items (Admin sees all, Member sees own)
  GET    /organizations/{id}/audit-logs        – list audit logs (Admin)
  POST   /organizations/{id}/audit-logs/ask    – AI chatbot (Admin)
"""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.deps import get_current_user, get_membership, require_admin
from app.database import get_db
from app.models.audit_log import AuditLog
from app.models.item import Item
from app.models.membership import Membership, RoleEnum
from app.models.organization import Organization
from app.models.user import User
from app.schemas.audit_log import (
    AuditLogResponse,
    ChatbotRequest,
    PaginatedAuditLogsResponse,
)
from app.schemas.item import CreateItemRequest, ItemDetailResponse, ItemResponse, PaginatedItemsResponse
from app.schemas.organization import (
    CreateOrgRequest,
    InviteUserRequest,
    MemberResponse,
    OrgResponse,
    PaginatedMembersResponse,
)
from app.services.ai_service import ask_llm

router = APIRouter(tags=["Organizations"])


# ── helpers ───────────────────────────────────────────────────────────────────

async def _log(
    db: AsyncSession,
    org_id: int,
    user_id: int | None,
    action: str,
    details: dict | None = None,
) -> None:
    db.add(
        AuditLog(org_id=org_id, user_id=user_id, action=action, details=details or {})
    )
    # We intentionally do NOT commit here – callers commit as part of their own transaction.


# ── Organization ──────────────────────────────────────────────────────────────

@router.post("/organization", response_model=OrgResponse, status_code=status.HTTP_201_CREATED)
async def create_organization(
    body: CreateOrgRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> OrgResponse:
    org = Organization(name=body.org_name, created_by=current_user.id)
    db.add(org)
    await db.flush()

    # Creator automatically becomes Admin
    membership = Membership(
        user_id=current_user.id, org_id=org.id, role=RoleEnum.admin
    )
    db.add(membership)

    await _log(
        db,
        org_id=org.id,
        user_id=current_user.id,
        action="organization_created",
        details={"org_name": body.org_name},
    )

    await db.commit()
    return OrgResponse(org_id=org.id)


# ── Invite user ───────────────────────────────────────────────────────────────

@router.post(
    "/organization/{org_id}/user",
    response_model=MemberResponse,
    status_code=status.HTTP_201_CREATED,
)
async def invite_user(
    org_id: int,
    body: InviteUserRequest,
    _admin: Annotated[Membership, Depends(require_admin)],
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> MemberResponse:
    # Find target user by email
    result = await db.execute(select(User).where(User.email == body.email))
    target_user = result.scalar_one_or_none()
    if target_user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User with this email not found",
        )

    # Check if already a member
    existing = await db.execute(
        select(Membership).where(
            Membership.user_id == target_user.id,
            Membership.org_id == org_id,
        )
    )
    if existing.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="User is already a member of this organization",
        )

    membership = Membership(
        user_id=target_user.id, org_id=org_id, role=body.role
    )
    db.add(membership)

    await _log(
        db,
        org_id=org_id,
        user_id=current_user.id,
        action="user_invited",
        details={"invited_email": body.email, "role": body.role.value},
    )

    await db.commit()
    await db.refresh(membership)

    return MemberResponse(
        id=membership.id,
        user_id=membership.user_id,
        org_id=membership.org_id,
        role=membership.role,
        email=target_user.email,
        full_name=target_user.full_name,
        created_at=membership.created_at,
    )


# ── List members (paginated) ──────────────────────────────────────────────────

@router.get("/organizations/{org_id}/users", response_model=PaginatedMembersResponse)
async def list_members(
    org_id: int,
    _admin: Annotated[Membership, Depends(require_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
) -> PaginatedMembersResponse:
    # Total count
    count_result = await db.execute(
        select(func.count(Membership.id)).where(Membership.org_id == org_id)
    )
    total = count_result.scalar_one()

    # Paginated rows with joined User
    result = await db.execute(
        select(Membership)
        .options(selectinload(Membership.user))
        .where(Membership.org_id == org_id)
        .order_by(Membership.created_at)
        .limit(limit)
        .offset(offset)
    )
    memberships = result.scalars().all()

    items = [
        MemberResponse(
            id=m.id,
            user_id=m.user_id,
            org_id=m.org_id,
            role=m.role,
            email=m.user.email,
            full_name=m.user.full_name,
            created_at=m.created_at,
        )
        for m in memberships
    ]

    return PaginatedMembersResponse(total=total, limit=limit, offset=offset, items=items)


# ── Full-text search ──────────────────────────────────────────────────────────

@router.get("/organizations/{org_id}/users/search", response_model=list[MemberResponse])
async def search_members(
    org_id: int,
    q: str = Query(..., min_length=1),
    _admin: Annotated[Membership, Depends(require_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> list[MemberResponse]:
    """
    Full-text search over members using PostgreSQL tsvector/tsquery.
    The GIN index on users.search_vector makes this fast.
    """
    result = await db.execute(
        select(Membership, User)
        .join(User, Membership.user_id == User.id)
        .where(
            Membership.org_id == org_id,
            User.search_vector.op("@@")(func.plainto_tsquery("english", q)),
        )
        .order_by(Membership.created_at)
    )
    rows = result.all()

    return [
        MemberResponse(
            id=m.id,
            user_id=m.user_id,
            org_id=m.org_id,
            role=m.role,
            email=u.email,
            full_name=u.full_name,
            created_at=m.created_at,
        )
        for m, u in rows
    ]


# ── Items ─────────────────────────────────────────────────────────────────────

@router.post(
    "/organizations/{org_id}/item",
    response_model=ItemResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_item(
    org_id: int,
    body: CreateItemRequest,
    membership: Annotated[Membership, Depends(get_membership)],
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ItemResponse:
    item = Item(
        org_id=org_id,
        user_id=current_user.id,
        details=body.item_details,
    )
    db.add(item)
    await db.flush()

    await _log(
        db,
        org_id=org_id,
        user_id=current_user.id,
        action="item_created",
        details={"item_id": item.id},
    )

    await db.commit()
    return ItemResponse(item_id=item.id)


@router.get("/organizations/{org_id}/item", response_model=PaginatedItemsResponse)
async def list_items(
    org_id: int,
    membership: Annotated[Membership, Depends(get_membership)],
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
) -> PaginatedItemsResponse:
    base_filter = [Item.org_id == org_id]

    # Members can only see their own items; Admins see all
    if membership.role == RoleEnum.member:
        base_filter.append(Item.user_id == current_user.id)

    count_result = await db.execute(
        select(func.count(Item.id)).where(*base_filter)
    )
    total = count_result.scalar_one()

    result = await db.execute(
        select(Item)
        .where(*base_filter)
        .order_by(Item.created_at)
        .limit(limit)
        .offset(offset)
    )
    items_db = result.scalars().all()

    # Log the list action
    await _log(
        db,
        org_id=org_id,
        user_id=current_user.id,
        action="items_listed",
        details={"role": membership.role.value},
    )
    await db.commit()

    return PaginatedItemsResponse(
        total=total,
        limit=limit,
        offset=offset,
        items=[ItemDetailResponse.model_validate(i) for i in items_db],
    )


# ── Audit Logs ────────────────────────────────────────────────────────────────

@router.get("/organizations/{org_id}/audit-logs", response_model=PaginatedAuditLogsResponse)
async def list_audit_logs(
    org_id: int,
    _admin: Annotated[Membership, Depends(require_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
) -> PaginatedAuditLogsResponse:
    count_result = await db.execute(
        select(func.count(AuditLog.id)).where(AuditLog.org_id == org_id)
    )
    total = count_result.scalar_one()

    result = await db.execute(
        select(AuditLog)
        .where(AuditLog.org_id == org_id)
        .order_by(AuditLog.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    logs = result.scalars().all()

    return PaginatedAuditLogsResponse(
        total=total,
        limit=limit,
        offset=offset,
        items=[AuditLogResponse.model_validate(log) for log in logs],
    )


# ── AI Chatbot ────────────────────────────────────────────────────────────────

@router.post("/organizations/{org_id}/audit-logs/ask")
async def ask_about_logs(
    org_id: int,
    body: ChatbotRequest,
    _admin: Annotated[Membership, Depends(require_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """
    Ask the AI chatbot a question about today's audit logs.
    Set stream=true to receive a Server-Sent Events stream.
    """
    from datetime import date, datetime, timezone

    today_start = datetime.combine(date.today(), datetime.min.time()).replace(
        tzinfo=timezone.utc
    )

    result = await db.execute(
        select(AuditLog)
        .where(
            AuditLog.org_id == org_id,
            AuditLog.created_at >= today_start,
        )
        .order_by(AuditLog.created_at)
    )
    logs_db = result.scalars().all()

    logs_payload = [
        {
            "created_at": log.created_at,
            "action": log.action,
            "user_id": log.user_id,
            "details": log.details,
        }
        for log in logs_db
    ]

    answer = await ask_llm(question=body.question, logs=logs_payload, stream=body.stream)

    if body.stream:
        async def event_generator() -> AsyncGenerator[str, None]:
            async for chunk in answer:
                yield f"data: {json.dumps({'content': chunk})}\n\n"
            yield "data: [DONE]\n\n"

        return StreamingResponse(event_generator(), media_type="text/event-stream")

    return {"answer": answer}
