from datetime import datetime
from math import isfinite
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


AssistanceCategory = Literal[
    "FOOD", "DRINKING_WATER", "MEDICAL_ASSISTANCE", "EMERGENCY_RESCUE",
    "EVACUATION", "TEMPORARY_SHELTER", "TRANSPORTATION", "CLOTHING",
    "ESSENTIAL_MEDICINES", "SANITATION_SUPPLIES", "OTHER_ESSENTIAL_ASSISTANCE",
]

_CATEGORY_ALIASES = {"WATER": "DRINKING_WATER", "MEDICAL": "MEDICAL_ASSISTANCE",
                     "RESCUE": "EMERGENCY_RESCUE", "SHELTER": "TEMPORARY_SHELTER",
                     "TRANSPORT": "TRANSPORTATION", "SANITATION": "SANITATION_SUPPLIES",
                     "OTHER": "OTHER_ESSENTIAL_ASSISTANCE"}


class ReliefRequestCreate(BaseModel):
    disaster_id: int
    description: str = Field(min_length=5, max_length=4000)
    location: str = Field(min_length=2, max_length=200)
    people_count: int = Field(gt=0, le=10000)
    assistance_type: list[AssistanceCategory] = Field(min_length=1, max_length=11)
    adults_count: int | None = Field(default=None, ge=0, le=10000)
    children_count: int | None = Field(default=None, ge=0, le=10000)
    vulnerable_people: list[Literal["INFANT", "CHILD", "OLDER_ADULT", "PREGNANT", "DISABILITY", "SERIOUS_ILLNESS", "OTHER"]] = Field(default_factory=list, max_length=20)
    resource_requirements: dict[str, int] = Field(default_factory=dict, max_length=20)
    preferred_language: Literal["en", "te", "hi"] = "en"
    urgent_requirements: list[str] = Field(default_factory=list, max_length=20)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    location_accuracy_m: float | None = Field(default=None, ge=0, le=10000)
    location_source: Literal["BROWSER_GPS", "MANUAL_COORDINATES", "MANUAL_ADDRESS"] = "MANUAL_ADDRESS"
    location_confirmed: bool = False
    location_captured_at: datetime | None = None
    state: str | None = Field(default=None, max_length=100)
    district: str | None = Field(default=None, max_length=120)
    city: str | None = Field(default=None, max_length=120)
    mandal: str | None = Field(default=None, max_length=120)
    village: str | None = Field(default=None, max_length=120)
    ward: str | None = Field(default=None, max_length=120)
    colony: str | None = Field(default=None, max_length=160)
    locality: str | None = Field(default=None, max_length=160)
    postal_code: str | None = Field(default=None, max_length=12)

    @field_validator("assistance_type", mode="before")
    @classmethod
    def normalize_categories(cls, value: Any) -> Any:
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, (list, tuple)):
            raise ValueError("Assistance categories must be a list")
        normalized = []
        for item in value:
            if not isinstance(item, str):
                raise ValueError("Assistance categories must be text values")
            category = item.strip().upper().replace(" ", "_")
            category = _CATEGORY_ALIASES.get(category, category)
            normalized.append(category)
        return list(dict.fromkeys(normalized))

    @field_validator("resource_requirements")
    @classmethod
    def validate_requirements(cls, value: dict[str, int]) -> dict[str, int]:
        if any(not name.strip() or quantity <= 0 for name, quantity in value.items()):
            raise ValueError("Requested resource quantities must be positive")
        return {name.strip()[:80]: quantity for name, quantity in value.items()}

    @model_validator(mode="after")
    def validate_location_and_population(self):
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("Latitude and longitude must be provided together")
        if self.latitude is not None and (not isfinite(self.latitude) or not isfinite(self.longitude)):
            raise ValueError("Coordinates must be finite")
        if self.location_accuracy_m is not None and not isfinite(self.location_accuracy_m):
            raise ValueError("Location accuracy must be finite")
        if self.location_source == "BROWSER_GPS" and self.latitude is not None and (not self.location_confirmed or self.location_captured_at is None):
            raise ValueError("Browser location must be confirmed as the incident location")
        if self.adults_count is not None and self.children_count is not None and self.adults_count + self.children_count > self.people_count:
            raise ValueError("Adults and children cannot exceed the affected population")
        if any(not item.strip() or len(item) > 160 for item in self.urgent_requirements):
            raise ValueError("Urgent requirements must be non-empty and concise")
        return self


class ReliefRequestUpdate(BaseModel):
    description: str | None = Field(default=None, min_length=5, max_length=4000)
    location: str | None = Field(default=None, min_length=2, max_length=200)
    people_count: int | None = Field(default=None, gt=0, le=10000)
    assistance_type: list[AssistanceCategory] | None = None
    adults_count: int | None = Field(default=None, ge=0)
    children_count: int | None = Field(default=None, ge=0)
    vulnerable_people: list[Literal["INFANT", "CHILD", "OLDER_ADULT", "PREGNANT", "DISABILITY", "SERIOUS_ILLNESS", "OTHER"]] | None = None
    resource_requirements: dict[str, int] | None = None
    urgent_requirements: list[str] | None = None
    preferred_language: Literal["en", "te", "hi"] | None = None
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    location_accuracy_m: float | None = Field(default=None, ge=0, le=10000)
    location_source: Literal["BROWSER_GPS", "MANUAL_COORDINATES", "MANUAL_ADDRESS"] | None = None
    location_confirmed: bool | None = None
    location_captured_at: datetime | None = None
    state: str | None = Field(default=None, max_length=100)
    district: str | None = Field(default=None, max_length=120)
    city: str | None = Field(default=None, max_length=120)
    mandal: str | None = Field(default=None, max_length=120)
    village: str | None = Field(default=None, max_length=120)
    ward: str | None = Field(default=None, max_length=120)
    colony: str | None = Field(default=None, max_length=160)
    locality: str | None = Field(default=None, max_length=160)
    postal_code: str | None = Field(default=None, max_length=12)

    @field_validator("assistance_type", mode="before")
    @classmethod
    def normalize_update_categories(cls, value: Any) -> Any:
        if value is None:
            return None
        return ReliefRequestCreate.normalize_categories(value)

    @model_validator(mode="after")
    def validate_partial_update(self):
        if self.latitude is not None and not isfinite(self.latitude):
            raise ValueError("Coordinates must be finite")
        if self.longitude is not None and not isfinite(self.longitude):
            raise ValueError("Coordinates must be finite")
        if self.location_accuracy_m is not None and not isfinite(self.location_accuracy_m):
            raise ValueError("Location accuracy must be finite")
        if self.adults_count is not None and self.children_count is not None and self.people_count is not None:
            if self.adults_count + self.children_count > self.people_count:
                raise ValueError("Adults and children cannot exceed the affected population")
        return self


class ReliefRequestStatusUpdate(BaseModel):
    # AWAITING_APPROVAL and fulfillment states are owned by their dedicated
    # workflows; a generic status patch must not manufacture those states.
    status: str = Field(pattern="^(SUBMITTED|PENDING|PENDING_ANALYSIS|MANUAL_REVIEW|UNDER_REVIEW|APPROVED|ALLOCATED|DISPATCHED|IN_PROGRESS|PARTIALLY_FULFILLED|DELIVERED|COMPLETED|REJECTED|CANCELLED)$")
    reason: str = Field(min_length=5, max_length=500)


class ReliefRequestPriorityUpdate(BaseModel):
    priority: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]
    justification: str = Field(min_length=5, max_length=500)


class FraudReviewUpdate(BaseModel):
    status: Literal["CLEARED", "CONFIRMED", "INVESTIGATE"]
    remarks: str = Field(min_length=5, max_length=1000)


class ReliefRequestResponse(BaseModel):
    id: int
    public_reference_id: str
    citizen_id: int
    disaster_id: int
    description: str
    original_description: str | None = None
    contact_phone: str | None = None
    location: str
    # Incident area labels are needed by Administrator request review. These
    # are administrative locality fields, not the precise GPS coordinates.
    state: str | None = None
    district: str | None = None
    city: str | None = None
    people_count: int
    adults_count: int | None = None
    children_count: int | None = None
    vulnerable_people: list[str] = Field(default_factory=list)
    resource_requirements: dict[str, int] = Field(default_factory=dict)
    urgent_requirements: list[str] = Field(default_factory=list)
    preferred_language: str = "en"
    assistance_type: Any
    latitude: float | None = None
    longitude: float | None = None
    location_accuracy_m: float | None = None
    location_source: str = "MANUAL_ADDRESS"
    location_confirmed: bool = False
    location_zone: str = "UNKNOWN"
    location_distance_km: float | None = None
    location_config_version: int | None = None
    location_classified_at: datetime | None = None
    location_uncertain: bool = True
    submitted_location_zone: str = "UNKNOWN"
    submitted_location_distance_km: float | None = None
    submitted_location_config_version: int | None = None
    priority: str
    priority_reasons: list[str] = Field(default_factory=list)
    status: str
    created_at: datetime | None = None
    updated_at: datetime | None = None
    model_config = ConfigDict(from_attributes=True)
