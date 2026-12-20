from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator, field_validator


class VolunteerAvailabilityCreate(BaseModel):
    disaster_id: int
    operational_area: dict[str, str] = Field(default_factory=dict)
    available_from: datetime | None = None
    available_until: datetime | None = None
    skills: list[str] = Field(default_factory=list, max_length=50)
    capacity: int = Field(default=1, ge=1, le=20)
    confirmed_latitude: float | None = Field(default=None, ge=-90, le=90)
    confirmed_longitude: float | None = Field(default=None, ge=-180, le=180)

    @model_validator(mode="after")
    def coordinate_pair(self):
        if (self.confirmed_latitude is None) != (self.confirmed_longitude is None):
            raise ValueError("Both location coordinates must be provided together")
        if self.available_from and self.available_until and self.available_until <= self.available_from:
            raise ValueError("Availability end must follow its start")
        return self


class VolunteerAvailabilityUpdate(BaseModel):
    operational_area: dict[str, str] | None = None
    available_from: datetime | None = None
    available_until: datetime | None = None
    skills: list[str] | None = Field(default=None, max_length=50)
    capacity: int | None = Field(default=None, ge=1, le=20)
    status: Literal["AVAILABLE", "UNAVAILABLE", "WITHDRAWN"] | None = None


class AffiliationConsentCreate(BaseModel):
    organization_id: int


class SupportOfferCreate(BaseModel):
    disaster_id: int
    inventory_id: int | None = None
    vehicle_id: int | None = None
    shelter_id: int | None = None
    volunteer_capacity: int = Field(default=0, ge=0, le=10000)
    quantity: int = Field(default=1, gt=0, le=1_000_000)
    operational_area: dict[str, str] = Field(default_factory=dict)
    available_from: datetime | None = None
    available_until: datetime | None = None
    idempotency_key: str = Field(min_length=16, max_length=128)

    @model_validator(mode="after")
    def valid_window(self):
        targets = sum((self.inventory_id is not None, self.vehicle_id is not None, self.shelter_id is not None, self.volunteer_capacity > 0))
        if targets != 1:
            raise ValueError("Choose exactly one inventory, vehicle, shelter or volunteer-capacity offer")
        if self.available_from and self.available_until and self.available_until <= self.available_from:
            raise ValueError("Availability end must follow its start")
        return self


class InventoryAdjustment(BaseModel):
    adjustment_type: Literal["ADJUSTMENT", "DAMAGE"] = "ADJUSTMENT"
    quantity_delta: int = Field(ge=-1_000_000, le=1_000_000)
    reason: str = Field(min_length=5, max_length=500)
    idempotency_key: str = Field(min_length=16, max_length=128)

    @field_validator("quantity_delta")
    @classmethod
    def nonzero_adjustment(cls, value: int) -> int:
        if value == 0:
            raise ValueError("Inventory adjustment cannot be zero")
        return value

    @model_validator(mode="after")
    def valid_adjustment_kind(self):
        if self.adjustment_type == "DAMAGE" and self.quantity_delta < 0:
            raise ValueError("Damage quantity must be positive")
        return self


class AssignmentDecision(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


class AssignmentProgressCreate(BaseModel):
    progress_type: Literal["UPDATE", "BLOCKED", "COMPLETION_EVIDENCE"]
    note: str = Field(min_length=1, max_length=2000)
    details: dict[str, Any] = Field(default_factory=dict)


class DeliveryOTPRequest(BaseModel):
    pass


class DeliveryConfirm(BaseModel):
    code: str = Field(pattern=r"^\d{6}$")
    allocation_item_id: int
    quantity_delivered: int = Field(gt=0, le=1_000_000)
    idempotency_key: str = Field(min_length=16, max_length=128)


class ManualDeliveryConfirm(BaseModel):
    assignment_id: int
    allocation_item_id: int
    quantity_delivered: int = Field(gt=0, le=1_000_000)
    reason: str = Field(min_length=10, max_length=1000)
    idempotency_key: str = Field(min_length=16, max_length=128)


class ResourceReturnConfirm(BaseModel):
    quantity: int = Field(gt=0, le=1_000_000)
    reason: str = Field(min_length=5, max_length=500)
    idempotency_key: str = Field(min_length=16, max_length=128)


class RecordResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
