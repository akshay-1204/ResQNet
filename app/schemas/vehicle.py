from pydantic import BaseModel, Field, ConfigDict


class VehicleCreate(BaseModel):
    organization_id: int | None = None
    volunteer_id: int | None = None
    vehicle_type: str = Field(min_length=2, max_length=50)
    registration_number: str | None = Field(default=None, max_length=30)
    seating_capacity: int = Field(gt=0)


class VehicleUpdate(BaseModel):
    organization_id: int | None = None
    volunteer_id: int | None = None
    vehicle_type: str | None = Field(default=None, min_length=2, max_length=50)
    registration_number: str | None = Field(default=None, max_length=30)
    seating_capacity: int | None = Field(default=None, gt=0)
    availability_status: str | None = Field(
        default=None,
        pattern="^(AVAILABLE|UNAVAILABLE|IN_USE)$"
    )


class VehicleResponse(BaseModel):
    id: int
    organization_id: int | None = None
    volunteer_id: int | None = None
    vehicle_type: str
    registration_number: str | None = None
    seating_capacity: int
    availability_status: str

    model_config = ConfigDict(from_attributes=True)