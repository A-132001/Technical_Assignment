from datetime import datetime

from pydantic import BaseModel, EmailStr

from app.models.membership import RoleEnum


# ── Organization ──────────────────────────────────────────────────────────────

class CreateOrgRequest(BaseModel):
    org_name: str


class OrgResponse(BaseModel):
    org_id: int


# ── Membership / Users ────────────────────────────────────────────────────────

class InviteUserRequest(BaseModel):
    email: EmailStr
    role: RoleEnum = RoleEnum.member


class MemberResponse(BaseModel):
    id: int
    user_id: int
    org_id: int
    role: RoleEnum
    email: str
    full_name: str
    created_at: datetime

    model_config = {"from_attributes": True}


class PaginatedMembersResponse(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[MemberResponse]
