
from datetime import datetime
from typing import Literal
from pydantic import BaseModel, EmailStr, Field, ConfigDict, field_validator, SecretStr


# 1. USER CREATE SCHEMA
class UserCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    full_name: str = Field(min_length=2, max_length=100)
    email: EmailStr
    phone: str = Field(min_length=7, max_length=20)
    password: str = Field(min_length=8)

    @field_validator("full_name")
    @classmethod
    def normalize_full_name(cls, value: str) -> str:
        normalized = value.strip()
        if len(normalized) < 2:
            raise ValueError("Name must contain at least two non-space characters")
        return normalized

    @field_validator("phone")
    @classmethod
    def normalize_phone(cls, value: str) -> str:
        normalized = value.strip()
        if not 7 <= len(normalized) <= 20:
            raise ValueError("Phone number must contain 7 to 20 characters")
        return normalized

    @field_validator("password")
    @classmethod
    def password_max_utf8_bytes(cls, value: str) -> str:
        if len(value.encode("utf-8")) > 72:
            raise ValueError("Password must be at most 72 UTF-8 bytes")
        return value


# 2. USER LOGIN SCHEMA
class UserLogin(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)
    mfa_code: str | None = Field(default=None, min_length=6, max_length=20)


# 3. USER UPDATE SCHEMA
class UserUpdate(BaseModel):
    full_name: str | None = Field(default=None, min_length=2, max_length=100)
    phone: str | None = Field(default=None, min_length=7, max_length=20)


# 4. USER RESPONSE SCHEMA
class UserResponse(BaseModel):
    id: int
    public_reference_id: str | None = None
    full_name: str
    email: EmailStr
    phone: str
    role: str
    is_active: bool
    phone_verified_at: datetime | None = None
    phone_verified: bool = False
    phone_verification_status: str = "UNVERIFIED"
    phone_verification_method: str | None = None
    preferences: dict[str, bool] = Field(default_factory=dict)
    created_at: datetime | None = None

    model_config = ConfigDict(from_attributes=True)

    @field_validator("role", mode="before")
    @classmethod
    def present_ngo_role(cls, value: str) -> str:
        return "NGO" if str(value).upper() == "ORGANIZATION" else value


class UserStatusUpdate(BaseModel):
    is_active: bool
    remarks: str = Field(min_length=5, max_length=1000)


class UserRoleUpdate(BaseModel):
    role: Literal[
        "CITIZEN",
        "VOLUNTEER",
        "NGO",
        "RELIEF_COORDINATOR"
    ]
    remarks: str = Field(min_length=5, max_length=1000)


class UserPreferencesUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    low_bandwidth_mode: bool

class VolunteerRegistration(UserCreate):
    model_config = ConfigDict(extra="forbid")
    skills: list[str] = Field(default_factory=list, max_length=30)
    training_details: str | None = Field(default=None, max_length=4000)
    certifications: list[str] = Field(default_factory=list, max_length=50)
    operational_areas: list[str] = Field(default_factory=list, max_length=50)


class OrganizationRegistration(UserCreate):
    model_config = ConfigDict(extra="forbid")
    organization_name: str = Field(min_length=2, max_length=150)
    organization_address: str = Field(min_length=2, max_length=1000)
    registration_number: str | None = Field(default=None, max_length=100)
    registration_authority: str | None = Field(default=None, max_length=120)
    operational_areas: list[str] = Field(default_factory=list, max_length=50)


class AdminInitializationRequest(UserCreate):
    setup_token: str = Field(min_length=32, max_length=256)


class AdminMFAConfirmation(BaseModel):
    enrollment_token: str = Field(min_length=32, max_length=4096)
    code: str = Field(pattern=r"^\d{6}$")


class AdminRecoveryCodeReplacement(BaseModel):
    model_config = ConfigDict(extra="forbid")
    current_password: SecretStr = Field(min_length=1, max_length=128)
    mfa_code: str = Field(pattern=r"^\d{6}$")
    confirm_replacement: bool = False

    @field_validator("current_password")
    @classmethod
    def password_max_utf8_bytes(cls, value: SecretStr) -> SecretStr:
        if len(value.get_secret_value().encode("utf-8")) > 72:
            raise ValueError("Password must be at most 72 UTF-8 bytes")
        return value


class PasswordRecoveryRequest(BaseModel):
    email: EmailStr


class PasswordRecoveryConfirmation(BaseModel):
    token: str = Field(min_length=32, max_length=256)
    new_password: str = Field(min_length=8, max_length=128)

    @field_validator("new_password")
    @classmethod
    def password_max_utf8_bytes(cls, value: str) -> str:
        if len(value.encode("utf-8")) > 72:
            raise ValueError("Password must be at most 72 UTF-8 bytes")
        return value


class TokenRefreshRequest(BaseModel):
    refresh_token: str = Field(min_length=32, max_length=4096)
