
from datetime import datetime
from typing import Literal
from pydantic import BaseModel, Field, model_validator, ConfigDict


class ShelterLocation(BaseModel):
    shelter_id: int
    name: str
    address: str
    available_capacity: int = Field(ge=0)
    facilities: list[str] = Field(default_factory=list)

    latitude: float | None = Field(
        default=None, ge=-90, le=90
    )
    longitude: float | None = Field(
        default=None, ge=-180, le=180
    )

    distance_km: float | None = Field(
        default=None, ge=0
    )

    @model_validator(mode="after")
    def validate_gps_pair(self):
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError(
                "Shelter latitude and longitude must be provided together"
            )
        return self


class LocationResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    requested_location: str | None = None

    latitude: float | None = Field(
        default=None, ge=-90, le=90
    )
    longitude: float | None = Field(
        default=None, ge=-180, le=180
    )

    matched_disaster_id: int | None = None
    matched_disaster_location: str | None = None

    shelters: list[ShelterLocation] = Field(
        default_factory=list
    )

    missing_information: list[str] = Field(
        default_factory=list
    )

    submitted_zone: str | None = None
    submitted_config_version: int | None = None
    current_zone: Literal["RED", "YELLOW", "GREEN", "OUTSIDE", "UNKNOWN"] = "UNKNOWN"
    current_distance_km: float | None = Field(default=None, ge=0)
    current_config_version: int | None = None
    location_uncertain: bool = True
    current_classified_at: datetime | None = None
    eligibility_status: str = "MANUAL_REVIEW_REQUIRED"
    eligibility_reason: str | None = None

    @model_validator(mode="after")
    def validate_gps_pair(self):
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError(
                "Request latitude and longitude must be provided together"
            )
        return self


class ReverseGeocodeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    consent: Literal[True]

    @model_validator(mode="after")
    def finite_coordinates(self):
        from math import isfinite
        if not isfinite(self.latitude) or not isfinite(self.longitude):
            raise ValueError("Coordinates must be finite")
        return self


class ForwardGeocodeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    address: str = Field(min_length=3, max_length=300)
    consent: Literal[True]


class LocationSubmission(BaseModel):
    model_config = ConfigDict(extra="forbid")
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    accuracy_m: float | None = Field(default=None, ge=0, le=10000)
    captured_at: datetime
    source: Literal["BROWSER_GPS", "MANUAL_COORDINATES"]
    incident_confirmed: Literal[True]

    @model_validator(mode="after")
    def validate_capture(self):
        from math import isfinite
        if not isfinite(self.latitude) or not isfinite(self.longitude):
            raise ValueError("Coordinates must be finite")
        if self.accuracy_m is not None and not isfinite(self.accuracy_m):
            raise ValueError("Location accuracy must be finite")
        return self
