from datetime import datetime, timezone
from math import isfinite
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


Severity = Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]
Lifecycle = Literal["DRAFT", "ACTIVE", "RESPONSE", "RECOVERY", "CLOSED"]
Zone = Literal["RED", "YELLOW", "GREEN", "OUTSIDE", "UNKNOWN"]


def _coordinates(lat, lon, *, both_required=False):
    if (lat is None) != (lon is None):
        raise ValueError("Latitude and longitude must be provided together")
    if both_required and lat is None:
        raise ValueError("Epicentre latitude and longitude are required")
    for value, low, high, label in ((lat, -90, 90, "Latitude"), (lon, -180, 180, "Longitude")):
        if value is not None and (isinstance(value, bool) or not isfinite(float(value)) or not low <= float(value) <= high):
            raise ValueError(f"{label} must be a finite value between {low} and {high}")


def _utc_datetime(value):
    if value is None:
        return None
    parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


class DisasterCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_name: str = Field(min_length=2, max_length=150)
    disaster_type: str = Field(min_length=2, max_length=50)
    description: str | None = Field(default=None, max_length=5000)
    affected_location: str = Field(min_length=2, max_length=200)
    state: str | None = Field(default=None, max_length=100)
    district: str | None = Field(default=None, max_length=120)
    city: str | None = Field(default=None, max_length=120)
    mandal: str | None = Field(default=None, max_length=120)
    village: str | None = Field(default=None, max_length=120)
    ward: str | None = Field(default=None, max_length=120)
    locality: str | None = Field(default=None, max_length=160)
    postal_code: str | None = Field(default=None, max_length=12)
    severity: Severity
    started_at: datetime
    expected_end_at: datetime | None = None
    emergency_instructions: str | None = Field(default=None, max_length=5000)
    supported_relief_categories: list[str] = Field(default_factory=list, max_length=40)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)

    @field_validator("started_at", "expected_end_at", mode="before")
    @classmethod
    def normalize_effective_dates(cls, value):
        return _utc_datetime(value)

    @model_validator(mode="after")
    def validate_dates_and_coordinates(self):
        _coordinates(self.latitude, self.longitude)
        if self.expected_end_at and self.expected_end_at < self.started_at:
            raise ValueError("Expected end must be on or after disaster start")
        return self


class DisasterUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_name: str | None = Field(default=None, min_length=2, max_length=150)
    disaster_type: str | None = Field(default=None, min_length=2, max_length=50)
    description: str | None = Field(default=None, max_length=5000)
    affected_location: str | None = Field(default=None, min_length=2, max_length=200)
    state: str | None = Field(default=None, min_length=2, max_length=100)
    district: str | None = Field(default=None, min_length=2, max_length=120)
    city: str | None = Field(default=None, min_length=2, max_length=120)
    mandal: str | None = Field(default=None, max_length=120)
    village: str | None = Field(default=None, max_length=120)
    ward: str | None = Field(default=None, max_length=120)
    locality: str | None = Field(default=None, max_length=160)
    postal_code: str | None = Field(default=None, max_length=12)
    severity: Severity | None = None
    started_at: datetime | None = None
    expected_end_at: datetime | None = None
    emergency_instructions: str | None = Field(default=None, max_length=5000)
    supported_relief_categories: list[str] | None = Field(default=None, max_length=40)

    @field_validator("started_at", "expected_end_at", mode="before")
    @classmethod
    def normalize_effective_dates(cls, value):
        return _utc_datetime(value)


class DisasterStatusUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Lifecycle | Literal["CONTAINED", "RESOLVED"]
    reason: str | None = Field(default=None, max_length=500)


class DisasterZoneUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    red_radius_km: float = Field(gt=0, le=500)
    yellow_radius_km: float = Field(gt=0, le=500)
    green_radius_km: float = Field(gt=0, le=500)
    reason: str = Field(min_length=5, max_length=500)
    effective_at: datetime | None = None

    @field_validator("effective_at", mode="before")
    @classmethod
    def normalize_effective_at(cls, value):
        return _utc_datetime(value)

    @model_validator(mode="after")
    def validate_order_and_finite(self):
        _coordinates(self.latitude, self.longitude, both_required=True)
        values = (self.red_radius_km, self.yellow_radius_km, self.green_radius_km)
        if any(not isfinite(value) for value in values):
            raise ValueError("Zone radii must be finite")
        if not self.red_radius_km < self.yellow_radius_km < self.green_radius_km:
            raise ValueError("Radii must satisfy red < yellow < green")
        return self


class AffectedAreaCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=2, max_length=200)
    severity: Severity
    state: str = Field(min_length=2, max_length=100)
    district: str = Field(min_length=2, max_length=120)
    city: str | None = Field(default=None, max_length=120)
    mandal: str | None = Field(default=None, max_length=120)
    village: str | None = Field(default=None, max_length=120)
    ward: str | None = Field(default=None, max_length=120)
    locality: str | None = Field(default=None, max_length=160)
    postal_code: str | None = Field(default=None, max_length=12)
    geometry: dict | None = None


class EmergencyInstructionsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    instructions: str = Field(min_length=1, max_length=5000)


class DisasterResponse(BaseModel):
    id: int
    public_reference_id: str
    event_name: str
    disaster_type: str
    description: str | None = None
    affected_location: str
    state: str | None = None
    district: str | None = None
    city: str | None = None
    mandal: str | None = None
    village: str | None = None
    ward: str | None = None
    locality: str | None = None
    postal_code: str | None = None
    severity: str
    status: Lifecycle
    started_at: datetime
    expected_end_at: datetime | None = None
    closed_at: datetime | None = None
    latitude: float | None = None
    longitude: float | None = None
    emergency_instructions: str | None = None
    supported_relief_categories: list[str] = Field(default_factory=list)
    red_radius_km: float | None = None
    yellow_radius_km: float | None = None
    green_radius_km: float | None = None
    zone_config_version: int = 0
    activated_at: datetime | None = None
    created_by_id: int | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    model_config = ConfigDict(from_attributes=True)


class DisasterDiscoveryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    accuracy_m: float | None = Field(default=None, ge=0, le=10000)
    captured_at: datetime | None = None
    source: Literal["BROWSER_GPS", "MANUAL_COORDINATES", "MANUAL_ADDRESS"] = "MANUAL_ADDRESS"
    confirmed: bool = False
    location: str | None = Field(default=None, max_length=300)
    state: str | None = Field(default=None, max_length=100)
    district: str | None = Field(default=None, max_length=120)
    city: str | None = Field(default=None, max_length=120)
    mandal: str | None = Field(default=None, max_length=120)
    village: str | None = Field(default=None, max_length=120)
    ward: str | None = Field(default=None, max_length=120)
    locality: str | None = Field(default=None, max_length=160)
    postal_code: str | None = Field(default=None, max_length=12)
    category: str | None = Field(default=None, max_length=50)

    @field_validator("captured_at", mode="before")
    @classmethod
    def normalize_captured_at(cls, value):
        return _utc_datetime(value)

    @model_validator(mode="after")
    def validate_location(self):
        _coordinates(self.latitude, self.longitude)
        if self.source == "BROWSER_GPS" and not self.confirmed:
            raise ValueError("Confirm that the detected location is the incident location")
        if self.source == "MANUAL_ADDRESS" and not any((self.location, self.district, self.city, self.village, self.locality, self.ward)):
            raise ValueError("Provide a confirmed incident address or coordinates")
        return self


class GeographicClassificationResponse(BaseModel):
    disaster_reference_id: str
    distance_km: float | None
    zone: Zone
    classified_at: datetime
    location_accuracy_m: float | None
    config_version: int
    confidence: str
    uncertainty_indicator: bool
    uncertainty_reason: str | None = None


class DisasterDiscoveryResponse(DisasterResponse):
    classification: GeographicClassificationResponse | None = None
    eligibility: str
    eligibility_reason: str | None = None


class EmergencyReportCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    disaster_id: int | None = None
    report_type: str = Field(min_length=2, max_length=50)
    description: str = Field(min_length=5, max_length=4000)
    location: str = Field(min_length=2, max_length=300)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    accuracy_m: float | None = Field(default=None, ge=0, le=10000)
    source: Literal["BROWSER_GPS", "MANUAL_COORDINATES", "MANUAL_ADDRESS"] = "MANUAL_ADDRESS"
    confirmed: bool = False
    captured_at: datetime | None = None
    state: str | None = Field(default=None, max_length=100)
    district: str | None = Field(default=None, max_length=120)
    city: str | None = Field(default=None, max_length=120)
    mandal: str | None = Field(default=None, max_length=120)
    village: str | None = Field(default=None, max_length=120)
    ward: str | None = Field(default=None, max_length=120)
    colony: str | None = Field(default=None, max_length=160)
    locality: str | None = Field(default=None, max_length=160)
    postal_code: str | None = Field(default=None, max_length=12)

    @field_validator("captured_at", mode="before")
    @classmethod
    def normalize_captured_at(cls, value):
        return _utc_datetime(value)

    @model_validator(mode="after")
    def validate_coordinates_and_consent(self):
        _coordinates(self.latitude, self.longitude)
        if self.source == "BROWSER_GPS" and (not self.confirmed or self.latitude is None):
            raise ValueError("Confirm browser coordinates as the incident location")
        return self


class EmergencyReportResponse(BaseModel):
    id: int
    public_reference_id: str
    disaster_id: int | None
    report_type: str
    status: str
    location_zone: Zone
    created_at: datetime
    message: str | None = None
    model_config = ConfigDict(from_attributes=True)


class EmergencyReportStatusUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["UNDER_REVIEW", "REFERRED", "RESOLVED", "CLOSED"]
    reason: str | None = Field(default=None, max_length=500)
