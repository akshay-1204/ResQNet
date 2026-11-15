from datetime import datetime
from typing import Any
from pydantic import BaseModel, Field, ConfigDict


class VolunteerCreate(BaseModel):
    organization_id: int | None = None
    skills: Any | None = None
    training_details: str | None = None


class VolunteerUpdate(BaseModel):
    organization_id: int | None = None
    skills: Any | None = None
    training_details: str | None = None
    availability_status: str | None = Field(
        default=None,
        pattern="^(AVAILABLE|UNAVAILABLE|ON_DUTY)$"
    )


class VolunteerVerificationUpdate(BaseModel):
    verification_status: str = Field(
        pattern="^(PENDING|VERIFIED|REJECTED)$"
    )


class VolunteerResponse(BaseModel):
    id: int
    user_id: int
    organization_id: int | None = None
    skills: Any | None = None
    training_details: str | None = None
    availability_status: str
    verification_status: str
    created_at: datetime | None = None

    model_config = ConfigDict(from_attributes=True)