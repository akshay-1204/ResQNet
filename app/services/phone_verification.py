"""Genuine phone-control provenance derived from existing audit and OTP records.

The phone_verified_at timestamp is retained as history, but is never sufficient
proof on its own. Existing audit actions plus OTPChallenge.delivery_mode provide
the current proof without a schema migration. Records with no conclusive source
are deliberately treated as UNVERIFIED.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from sqlalchemy.orm import Session

from app.models.models import AuditLog, OTPChallenge, Organization, OrganizationApplicant, User

PhoneVerificationStatus = Literal["UNVERIFIED", "MOCK", "MANUAL", "PROVIDER"]
_PHONE_AUDIT_ACTIONS = ("RESPONDER_PHONE_MANUALLY_VERIFIED", "MOBILE_PHONE_VERIFIED")


@dataclass(frozen=True)
class PhoneVerification:
    status: PhoneVerificationStatus
    verified_at: datetime | None = None

    @property
    def is_genuine(self) -> bool:
        return self.status in {"MANUAL", "PROVIDER"}


def classify_phone_verification(
    verified_at: object | None,
    audit_action: str | None,
    otp_delivery_mode: str | None = None,
) -> PhoneVerificationStatus:
    """Pure policy function, also used by focused non-database regression checks."""
    if verified_at is None:
        return "UNVERIFIED"
    if audit_action == "RESPONDER_PHONE_MANUALLY_VERIFIED":
        return "MANUAL"
    if audit_action == "MOBILE_PHONE_VERIFIED":
        if otp_delivery_mode == "PROVIDER":
            return "PROVIDER"
        if otp_delivery_mode == "MOCK":
            return "MOCK"
    return "UNVERIFIED"


def _latest_user_phone_action(db: Session, user_id: int) -> AuditLog | None:
    return (
        db.query(AuditLog)
        .filter(
            AuditLog.entity_type == "USER",
            AuditLog.entity_id == user_id,
            AuditLog.action.in_(_PHONE_AUDIT_ACTIONS),
        )
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .first()
    )


def phone_verification(db: Session, user: User | None) -> PhoneVerification:
    if user is None or user.phone_verified_at is None:
        return PhoneVerification("UNVERIFIED", getattr(user, "phone_verified_at", None))

    audit = _latest_user_phone_action(db, user.id)
    if audit and audit.action == "RESPONDER_PHONE_MANUALLY_VERIFIED":
        return PhoneVerification("MANUAL", user.phone_verified_at)

    delivery_mode = None
    if audit and audit.action == "MOBILE_PHONE_VERIFIED":
        # Confirmation and user timestamp are assigned the same UTC instant.
        # Exact matching avoids attributing a different or later OTP challenge.
        challenge = (
            db.query(OTPChallenge)
            .filter(
                OTPChallenge.user_id == user.id,
                OTPChallenge.purpose == "PHONE_VERIFICATION",
                OTPChallenge.consumed_at == user.phone_verified_at,
            )
            .order_by(OTPChallenge.id.desc())
            .first()
        )
        delivery_mode = challenge.delivery_mode if challenge else None

    status = classify_phone_verification(
        user.phone_verified_at,
        audit.action if audit else None,
        delivery_mode,
    )
    return PhoneVerification(status, user.phone_verified_at if status != "UNVERIFIED" else None)


def organization_contact_phone_verification(
    db: Session,
    organization: Organization | None,
    representative: User | None = None,
) -> PhoneVerification:
    if organization is None or organization.contact_verified_at is None:
        return PhoneVerification("UNVERIFIED", getattr(organization, "contact_verified_at", None))

    if (
        representative is not None
        and organization.contact_phone.strip() == representative.phone.strip()
        and organization.contact_verified_at == representative.phone_verified_at
    ):
        return phone_verification(db, representative)

    audit = (
        db.query(AuditLog)
        .filter(
            AuditLog.entity_type == "ORGANIZATION",
            AuditLog.entity_id == organization.id,
            AuditLog.action == "ORGANIZATION_CONTACT_PHONE_MANUALLY_VERIFIED",
        )
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .first()
    )
    if audit:
        return PhoneVerification("MANUAL", organization.contact_verified_at)
    return PhoneVerification("UNVERIFIED")


def organization_phone_proofs(
    db: Session,
    organization: Organization | None,
) -> tuple[User | None, PhoneVerification, PhoneVerification]:
    applicant = (
        db.query(OrganizationApplicant)
        .filter(OrganizationApplicant.organization_id == organization.id)
        .first()
        if organization else None
    )
    representative = db.get(User, applicant.user_id) if applicant else None
    representative_proof = phone_verification(db, representative)
    contact_proof = organization_contact_phone_verification(db, organization, representative)
    return representative, representative_proof, contact_proof


def organization_phone_eligible(db: Session, organization: Organization | None) -> bool:
    if organization is None:
        return False
    _representative, representative_proof, contact_proof = organization_phone_proofs(db, organization)
    return representative_proof.is_genuine and contact_proof.is_genuine
