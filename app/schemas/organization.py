from datetime import datetime
from pydantic import BaseModel, EmailStr, Field, ConfigDict


class OrganizationCreate(BaseModel):
    name: str = Field(min_length=2, max_length=150)
    registration_number: str | None = None
    description: str | None = None
    address: str
    contact_email: EmailStr
    contact_phone: str = Field(min_length=7, max_length=20)


class OrganizationUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=150)
    registration_number: str | None = None
    description: str | None = None
    address: str | None = None
    contact_email: EmailStr | None = None
    contact_phone: str | None = Field(default=None, min_length=7, max_length=20)


class OrganizationVerificationUpdate(BaseModel):
    verification_status: str = Field(pattern="^(PENDING|VERIFIED|REJECTED)$")


class OrganizationResponse(BaseModel):
    id: int
    name: str
    registration_number: str | None = None
    description: str | None = None
    address: str
    contact_email: EmailStr
    contact_phone: str
    verification_status: str
    created_at: datetime | None = None

    model_config = ConfigDict(from_attributes=True)