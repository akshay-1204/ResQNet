
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, ConfigDict, model_validator


class ShelterCreate(BaseModel):
    name: str = Field(min_length=2, max_length=150)
    address: str
    manager_id: int
    total_capacity: int = Field(gt=0)
    current_occupancy: int = Field(default=0, ge=0)
    facilities: Any | None = None
    operational_status: str = Field(default="PENDING_REVIEW", pattern="^(OPERATIONAL|MAINTENANCE|CLOSED|PENDING_REVIEW)$")
    accessibility: dict[str, Any] = Field(default_factory=dict)
    organization_id: int | None = None

    latitude: float | None = Field(
        default=None, ge=-90, le=90
    )
    longitude: float | None = Field(
        default=None, ge=-180, le=180
    )

    @model_validator(mode="after")
    def validate_occupancy(self):
        if self.current_occupancy > self.total_capacity:
            raise ValueError(
                "Current occupancy cannot exceed total capacity"
            )
        return self

    @model_validator(mode="after")
    def validate_gps_pair(self):
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError(
                "Latitude and longitude must be provided together"
            )
        return self


class ShelterUpdate(BaseModel):
    name: str | None = None
    address: str | None = None
    manager_id: int | None = None

    total_capacity: int | None = Field(
        default=None, gt=0
    )
    current_occupancy: int | None = Field(
        default=None, ge=0
    )

    facilities: Any | None = None
    operational_status: str | None = Field(default=None, pattern="^(OPERATIONAL|MAINTENANCE|CLOSED|PENDING_REVIEW)$")
    operationally_suitable: bool | None = None
    accessibility: dict[str, Any] | None = None
    organization_id: int | None = None

    status: str | None = Field(
        default=None,
        pattern="^(ACTIVE|FULL|INACTIVE|CLOSED)$"
    )

    latitude: float | None = Field(
        default=None, ge=-90, le=90
    )
    longitude: float | None = Field(
        default=None, ge=-180, le=180
    )


class ShelterResponse(BaseModel):
    id: int
    name: str
    address: str
    manager_id: int

    total_capacity: int
    current_occupancy: int
    reserved_occupancy: int = 0
    operational_status: str = "PENDING_REVIEW"
    operationally_suitable: bool = False
    accessibility: dict[str, Any] = Field(default_factory=dict)
    organization_id: int | None = None

    facilities: Any | None = None
    status: str

    latitude: float | None = None
    longitude: float | None = None

    created_at: datetime | None = None

    model_config = ConfigDict(from_attributes=True)
