from datetime import datetime
from pydantic import BaseModel, Field, ConfigDict


class DisasterCreate(BaseModel):
    event_name: str = Field(min_length=2, max_length=150)
    disaster_type: str = Field(min_length=2, max_length=50)
    description: str | None = None
    affected_location: str = Field(min_length=2, max_length=200)
    severity: str = Field(pattern="^(LOW|MEDIUM|HIGH|CRITICAL)$")
    started_at: datetime


class DisasterUpdate(BaseModel):
    event_name: str | None = Field(default=None, min_length=2, max_length=150)
    disaster_type: str | None = None
    description: str | None = None
    affected_location: str | None = None
    severity: str | None = Field(
        default=None,
        pattern="^(LOW|MEDIUM|HIGH|CRITICAL)$"
    )
    status: str | None = Field(
        default=None,
        pattern="^(ACTIVE|CONTAINED|RESOLVED|CLOSED)$"
    )


class DisasterResponse(BaseModel):
    id: int
    event_name: str
    disaster_type: str
    description: str | None = None
    affected_location: str
    severity: str
    status: str
    started_at: datetime
    created_at: datetime | None = None

    model_config = ConfigDict(from_attributes=True)