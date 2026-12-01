
from datetime import datetime
from typing import Literal
from pydantic import BaseModel, EmailStr, Field, ConfigDict


# 1. USER CREATE SCHEMA
class UserCreate(BaseModel):
    full_name: str = Field(min_length=2, max_length=100)
    email: EmailStr
    phone: str = Field(min_length=7, max_length=20)
    password: str = Field(min_length=8)


# 2. USER LOGIN SCHEMA
class UserLogin(BaseModel):
    email: EmailStr
    password: str


# 3. USER UPDATE SCHEMA
class UserUpdate(BaseModel):
    full_name: str | None = Field(default=None, min_length=2, max_length=100)
    phone: str | None = Field(default=None, min_length=7, max_length=20)


# 4. USER RESPONSE SCHEMA
class UserResponse(BaseModel):
    id: int
    full_name: str
    email: EmailStr
    phone: str
    role: str
    is_active: bool
    created_at: datetime | None = None

    model_config = ConfigDict(from_attributes=True)


class UserStatusUpdate(BaseModel):
    is_active: bool


class UserRoleUpdate(BaseModel):
    role: Literal[
        "ADMIN",
        "CITIZEN",
        "VOLUNTEER",
        "ORGANIZATION",
        "SHELTER_MANAGER",
        "RELIEF_COORDINATOR"
    ]

class VolunteerRegistration(UserCreate):
    model_config = ConfigDict(extra="forbid")
    skills: list[str] = Field(default_factory=list, max_length=30)
    training_details: str | None = Field(default=None, max_length=4000)


class OrganizationRegistration(UserCreate):
    model_config = ConfigDict(extra="forbid")
    organization_name: str = Field(min_length=2, max_length=150)
    organization_address: str = Field(min_length=2, max_length=1000)
    registration_number: str | None = Field(default=None, max_length=100)
