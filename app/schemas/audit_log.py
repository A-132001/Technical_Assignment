from datetime import datetime

from pydantic import BaseModel


class AuditLogResponse(BaseModel):
    id: int
    org_id: int
    user_id: int | None
    action: str
    details: dict | None
    created_at: datetime

    model_config = {"from_attributes": True}


class PaginatedAuditLogsResponse(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[AuditLogResponse]


class ChatbotRequest(BaseModel):
    question: str
    stream: bool = False
