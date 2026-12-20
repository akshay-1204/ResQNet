from datetime import datetime
from typing import Any
from pydantic import BaseModel, Field, ConfigDict, field_validator, model_validator
from app.schemas.identity import validate_review_remarks


class VolunteerCreate(BaseModel):
    organization_id: int | None = None
    skills: Any | None = None
    training_details: str | None = None
    certifications: list[str] = Field(default_factory=list, max_length=50)
    operational_areas: list[str] = Field(default_factory=list, max_length=50)

    @model_validator(mode="after")
    def cannot_claim_organization(self):
        if self.organization_id is not None:
            raise ValueError("Organization affiliation requires separate volunteer consent and organization approval")
        return self


class VolunteerUpdate(BaseModel):
    organization_id: int | None = None
    skills: Any | None = None
    training_details: str | None = None
    certifications: list[str] | None = Field(default=None, max_length=50)
    operational_areas: list[str] | None = Field(default=None, max_length=50)
    availability_status: str | None = Field(
        default=None,
        pattern="^(AVAILABLE|UNAVAILABLE|ON_DUTY)$"
    )


class VolunteerVerificationUpdate(BaseModel):
    verification_status: str = Field(pattern="^(PENDING|UNDER_REVIEW|ON_HOLD|VERIFIED|REJECTED|SUSPENDED)$")
    remarks: str | None = Field(default=None, max_length=500)

    @field_validator("remarks")
    @classmethod
    def remarks_are_safe(cls, value: str | None) -> str | None:
        return validate_review_remarks(value)


class VolunteerResponse(BaseModel):
    id: int
    public_reference_id: str | None = None
    user_id: int
    organization_id: int | None = None
    skills: Any | None = None
    training_details: str | None = None
    availability_status: str
    verification_status: str
    verification_remarks: str | None = None
    phone_verified: bool = False
    phone_verification_status: str = "UNVERIFIED"
    phone_verification_method: str | None = None
    identity_verification_method: str | None = None
    identity_verification_is_mock: bool | None = None
    identity_verified_genuine: bool = False
    identity_verification_status: str = "PENDING"
    operational_readiness_status: str = "PENDING"
    max_assignment_capacity: int = 1
    certifications: list[str] = Field(default_factory=list)
    operational_areas: list[str] = Field(default_factory=list)
    verified_at: datetime | None = None
    created_at: datetime | None = None

    model_config = ConfigDict(from_attributes=True)
