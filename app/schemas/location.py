
from pydantic import BaseModel, Field, model_validator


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

    @model_validator(mode="after")
    def validate_gps_pair(self):
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError(
                "Request latitude and longitude must be provided together"
            )
        return self
