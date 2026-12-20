from datetime import datetime
from pydantic import BaseModel, EmailStr, Field, ConfigDict, field_validator
from app.schemas.identity import validate_review_remarks


class OrganizationCreate(BaseModel):
    name: str = Field(min_length=2, max_length=150)
    registration_number: str | None = None
    description: str | None = None
    address: str
    contact_email: EmailStr
    contact_phone: str = Field(min_length=7, max_length=20)
    registration_authority: str | None = Field(default=None, max_length=120)
    operational_areas: list[str] = Field(default_factory=list, max_length=50)


class OrganizationUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=150)
    registration_number: str | None = None
    description: str | None = None
    address: str | None = None
    contact_email: EmailStr | None = None
    contact_phone: str | None = Field(default=None, min_length=7, max_length=20)
    registration_authority: str | None = Field(default=None, max_length=120)
    operational_areas: list[str] | None = Field(default=None, max_length=50)


class OrganizationOperationalAreasUpdate(BaseModel):
    operational_areas: list[str] = Field(max_length=50)

    @field_validator("operational_areas")
    @classmethod
    def normalize_areas(cls, values: list[str]) -> list[str]:
        normalized: list[str] = []
        seen: set[str] = set()
        for value in values:
            area = value.strip()
            if not area or len(area) > 120:
                raise ValueError("Each operational area must contain 1 to 120 characters")
            key = area.casefold()
            if key not in seen:
                normalized.append(area)
                seen.add(key)
        return normalized


class OrganizationVerificationUpdate(BaseModel):
    verification_status: str | None = Field(default=None, pattern="^(PENDING|UNDER_REVIEW|ON_HOLD|VERIFIED|REJECTED|SUSPENDED)$")
    registration_verification_status: str | None = Field(default=None, pattern="^(PENDING|UNDER_REVIEW|ON_HOLD|VERIFIED|REJECTED|SUSPENDED)$")
    manual_registration_evidence_reviewed: bool = False
    manual_registration_evidence_type: str | None = Field(default=None, pattern="^(GOVERNMENT_REGISTRATION_CERTIFICATE_IN_PERSON|OFFICIAL_REGISTRY_LOOKUP)$")
    remarks: str | None = Field(default=None, max_length=500)

    @field_validator("remarks")
    @classmethod
    def remarks_are_safe(cls, value: str | None) -> str | None:
        return validate_review_remarks(value)


class OrganizationResponse(BaseModel):
    id: int
    public_reference_id: str | None = None
    name: str
    registration_number: str | None = None
    description: str | None = None
    address: str
    contact_email: EmailStr
    contact_phone: str
    verification_status: str
    verification_remarks: str | None = None
    identity_verification_status: str = "PENDING"
    registration_verification_status: str = "PENDING"
    registration_authority: str | None = None
    operational_areas: list[str] = Field(default_factory=list)
    contact_verified_at: datetime | None = None
    contact_verification_status: str = "UNVERIFIED"
    contact_verification_method: str | None = None
    representative_phone_verified: bool = False
    representative_phone_verification_status: str = "UNVERIFIED"
    representative_phone_verification_method: str | None = None
    representative_identity_verification_method: str | None = None
    representative_identity_verification_is_mock: bool | None = None
    operational_eligibility_missing: list[str] = Field(default_factory=list)
    verified_at: datetime | None = None
    created_at: datetime | None = None

    model_config = ConfigDict(from_attributes=True)
