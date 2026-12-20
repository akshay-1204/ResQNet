from datetime import datetime
from typing import Any, Literal
from pydantic import BaseModel, ConfigDict, Field


class AllocationCreate(BaseModel):
    request_id: int
    shelter_id: int | None = None
    volunteer_id: int | None = None
    organization_id: int | None = None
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
    public_reference_id: str | None = None
    request_id: int
    request_reference_id: str | None = None
    approval_request_id: int | None = None
    shelter_id: int | None = None
    volunteer_id: int | None = None
    approved_by: int
    allocation_details: Any
    status: str
    dispatch_status: str | None = None
    reservation_statuses: list[dict[str, Any]] = Field(default_factory=list)
    assignment_statuses: list[dict[str, Any]] = Field(default_factory=list)
    created_at: datetime | None = None

    model_config = ConfigDict(from_attributes=True)

class VolunteerAssignmentResponse(BaseModel):
    """Only details needed by the volunteer assigned to a request."""
    id: int
    request_id: int
    status: str
    created_at: datetime | None = None
    location: str
    description: str
    people_count: int
    assistance_type: Any
