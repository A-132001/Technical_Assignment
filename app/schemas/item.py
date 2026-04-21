from datetime import datetime

from pydantic import BaseModel


class CreateItemRequest(BaseModel):
    item_details: dict


class ItemResponse(BaseModel):
    item_id: int


class ItemDetailResponse(BaseModel):
    id: int
    org_id: int
    user_id: int
    details: dict
    created_at: datetime

    model_config = {"from_attributes": True}


class PaginatedItemsResponse(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[ItemDetailResponse]
