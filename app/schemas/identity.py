from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


IdentityType = Literal["AADHAAR", "VOTER_ID", "DRIVING_LICENCE", "ALTERNATIVE"]
VerificationStatus = Literal["PENDING", "UNDER_REVIEW", "ON_HOLD", "VERIFIED", "REJECTED", "SUSPENDED"]


def validate_review_remarks(value: str | None) -> str | None:
    import re
    if value and re.search(r"(?<!\d)(?:\d[ -]?){8,16}(?!\d)", value):
        raise ValueError("Remarks must not contain identity or contact numbers")
    return value.strip() if value else value


class IdentityVerificationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    identity_type: IdentityType
    method: Literal["MOCK", "PROVIDER_HOSTED", "MANUAL"]
    purpose: str = Field(min_length=5, max_length=200)
    consent: Literal[True]


class IdentityVerificationReview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["UNDER_REVIEW", "ON_HOLD", "VERIFIED", "REJECTED", "SUSPENDED"]
    remarks: str | None = Field(default=None, max_length=500)
    manual_evidence_reviewed: bool = False
    manual_evidence_type: Literal["GOVERNMENT_PHOTO_ID_IN_PERSON", "ALTERNATIVE_GOVERNMENT_ID_IN_PERSON"] | None = None

    @field_validator("remarks")
    @classmethod
    def reject_sensitive_number_patterns(cls, value: str | None) -> str | None:
        return validate_review_remarks(value)


class ManualPhoneVerificationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    public_reference_id: str = Field(pattern=r"^RSQ-(VOL|NGO)-[0-9]{6}$")
    target: Literal["RESPONDER_PHONE", "ORGANIZATION_CONTACT_PHONE"]
    evidence_type: Literal["IN_PERSON_DEVICE_CONTROL", "CALLBACK_TO_REGISTERED_NUMBER"]
    evidence_confirmed: Literal[True]


class IdentityVerificationResponse(BaseModel):
    id: int
    identity_type: str
    method: str
    purpose: str
    consent_version: str
    status: str
    provider: str
    masked_identifier: str | None = None
    is_mock: bool
    submitted_at: datetime
    under_review_at: datetime | None = None
    verified_at: datetime | None = None
    administrator_remarks: str | None = None

    model_config = ConfigDict(from_attributes=True)


class MobileOTPStart(BaseModel):
    model_config = ConfigDict(extra="forbid")
    purpose: Literal["PHONE_VERIFICATION"] = "PHONE_VERIFICATION"


class MobileOTPConfirm(BaseModel):
    model_config = ConfigDict(extra="forbid")
    challenge_id: int
    code: str = Field(pattern=r"^\d{6}$")


class MobileOTPResponse(BaseModel):
    challenge_id: int
    status: Literal["SENT", "SIMULATED"]
    delivery_mode: Literal["MOCK", "PROVIDER"]
    expires_at: datetime
    resend_after: datetime


class VerificationWebhookEvent(BaseModel):
    """ResQNet's normalized event contract, not a provider-specific payload."""
    model_config = ConfigDict(extra="forbid")
    event_id: str = Field(min_length=8, max_length=200)
    provider_reference: str = Field(min_length=1, max_length=200)
    status: Literal["PENDING", "UNDER_REVIEW", "ON_HOLD", "VERIFIED", "REJECTED", "SUSPENDED"]


class IdentityCardTokenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    lifetime_seconds: int = Field(default=300, ge=30, le=900)


class IdentityCardRevokeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    qr_token: str = Field(min_length=32, max_length=4096)


class IdentityCardResponse(BaseModel):
    card_type: Literal["ResQNet Platform Identity Card"]
    public_reference_id: str
    display_name: str
    role: str
    verification_status: str
    issued_at: datetime
    organization: dict | None = None
    qr_token: str | None = None
    expires_at: datetime | None = None


class IdentityCardVerificationResponse(BaseModel):
    valid: bool
    card_type: Literal["ResQNet Platform Identity Card"] | None = None
    public_reference_id: str | None = None
    display_name: str | None = None
    role: str | None = None
    verification_status: str | None = None
    issued_at: datetime | None = None
    organization: dict | None = None
