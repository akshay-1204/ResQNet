from pydantic import BaseModel, Field, ConfigDict, model_validator


class VehicleCreate(BaseModel):
    organization_id: int | None = None
    volunteer_id: int | None = None
    vehicle_type: str = Field(min_length=2, max_length=50)
    registration_number: str | None = Field(default=None, max_length=30)
    seating_capacity: int = Field(gt=0)
    cargo_capacity_kg: float | None = Field(default=None, ge=0, le=100000)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    operational_areas: list[str] = Field(default_factory=list, max_length=50)

    @model_validator(mode="after")
    def coordinate_pair(self):
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("Both coordinates must be supplied together")
        return self


class VehicleUpdate(BaseModel):
    organization_id: int | None = None
    volunteer_id: int | None = None
    vehicle_type: str | None = Field(default=None, min_length=2, max_length=50)
    registration_number: str | None = Field(default=None, max_length=30)
    seating_capacity: int | None = Field(default=None, gt=0)
    cargo_capacity_kg: float | None = Field(default=None, ge=0, le=100000)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    operational_areas: list[str] | None = Field(default=None, max_length=50)
    availability_status: str | None = Field(
        default=None,
        pattern="^(AVAILABLE|UNAVAILABLE|IN_USE)$"
    )

    @model_validator(mode="after")
    def coordinate_pair(self):
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("Both coordinates must be supplied together")
        return self


class VehicleResponse(BaseModel):
    id: int
    organization_id: int | None = None
    volunteer_id: int | None = None
    vehicle_type: str
    registration_number: str | None = None
    seating_capacity: int
    availability_status: str
    cargo_capacity_kg: float | None = None
    latitude: float | None = None
    longitude: float | None = None
    operational_status: str = "PENDING_VERIFICATION"
    verification_status: str = "PENDING"
    is_ambulance: bool = False
    ambulance_verified: bool = False

    model_config = ConfigDict(from_attributes=True)
