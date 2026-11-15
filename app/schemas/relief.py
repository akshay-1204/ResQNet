
from datetime import datetime
from typing import Any
from pydantic import BaseModel, Field, ConfigDict, model_validator


class ReliefRequestCreate(BaseModel):
    disaster_id: int
    description: str = Field(min_length=5)
    location: str = Field(min_length=2, max_length=200)
    people_count: int = Field(gt=0)
    assistance_type: Any

    # Optional GPS coordinates
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)

    @model_validator(mode="after")
    def validate_gps_pair(self):
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError(
                "Latitude and longitude must be provided together"
            )
        return self


class ReliefRequestUpdate(BaseModel):
    description: str | None = None
    location: str | None = None
    people_count: int | None = Field(default=None, gt=0)
    assistance_type: Any | None = None

    # Optional GPS updates
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)


class ReliefRequestStatusUpdate(BaseModel):
    status: str = Field(
        pattern="^(PENDING|UNDER_REVIEW|APPROVED|REJECTED|ALLOCATED|COMPLETED)$"
    )


class ReliefRequestPriorityUpdate(BaseModel):
    priority: str = Field(
        pattern="^(LOW|MEDIUM|HIGH|CRITICAL)$"
    )


class ReliefRequestResponse(BaseModel):
    id: int
    citizen_id: int
    disaster_id: int
    description: str
    location: str
    people_count: int
    assistance_type: Any

    # GPS coordinates in response
    latitude: float | None = None
    longitude: float | None = None

    priority: str
    status: str
    created_at: datetime | None = None
    updated_at: datetime | None = None

    model_config = ConfigDict(from_attributes=True)
