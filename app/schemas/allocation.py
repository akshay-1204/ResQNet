from datetime import datetime
from typing import Any, Literal
from pydantic import BaseModel, ConfigDict


class AllocationCreate(BaseModel):
    request_id: int
    shelter_id: int | None = None
    volunteer_id: int | None = None
    allocation_details: Any


class AllocationUpdate(BaseModel):
    shelter_id: int | None = None
    volunteer_id: int | None = None
    allocation_details: Any | None = None


class AllocationStatusUpdate(BaseModel):
    status: Literal[
        "APPROVED",
        "IN_PROGRESS",
        "COMPLETED",
        "CANCELLED",
    ]


class AllocationResponse(BaseModel):
    id: int
    request_id: int
    shelter_id: int | None = None
    volunteer_id: int | None = None
    approved_by: int
    allocation_details: Any
    status: str
    created_at: datetime | None = None

    model_config = ConfigDict(from_attributes=True)