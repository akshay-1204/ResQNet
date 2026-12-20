from datetime import datetime
from pydantic import BaseModel, Field, ConfigDict


class CitizenCreate(BaseModel):
    address: str | None = None
    location: str = Field(min_length=2, max_length=200)
    emergency_contact: str | None = Field(default=None, max_length=20)


class CitizenUpdate(BaseModel):
    address: str | None = None
    location: str | None = Field(default=None, min_length=2, max_length=200)
    emergency_contact: str | None = Field(default=None, max_length=20)


class CitizenResponse(BaseModel):
    id: int
    public_reference_id: str | None = None
    user_id: int
    address: str | None = None
    location: str
    emergency_contact: str | None = None
    created_at: datetime | None = None

    model_config = ConfigDict(from_attributes=True)
