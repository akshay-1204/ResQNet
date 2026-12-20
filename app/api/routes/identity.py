"""Identity, mobile verification, privacy-safe review, and platform cards."""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from jose import JWTError
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.dependencies import get_current_user, require_roles
from app.core.security import (
    create_token, decode_access_token, purpose_secret_digest, purpose_secret_candidates,
    verify_purpose_secret_digest,
)
from app.database.db import get_db
from app.models.models import (
    AuditLog,
    Citizen,
    IdentityCardToken,
    IdentityVerification,
    IdentityVerificationEvent,
    IdentityWebhookEvent,
    OTPChallenge,
    Organization,
    OrganizationApplicant,
    ProfileVerificationEvent,
    User,
    Volunteer,
)
from app.schemas.identity import (
    IdentityCardRevokeRequest,
    IdentityCardTokenRequest,
    IdentityVerificationCreate,
    IdentityVerificationResponse,
    IdentityVerificationReview,
    VerificationWebhookEvent as IdentityWebhookPayload,
    IdentityCardVerificationResponse,
    MobileOTPConfirm,
    MobileOTPResponse,
    MobileOTPStart,
    ManualPhoneVerificationRequest,
)
from app.services.auth_service import enforce_rate_limit
from app.services.identity import IDENTITY_TRANSITIONS, InvalidWebhook, now_utc, validate_webhook_signature, require_review_reason
from app.services.notification_service import create_notification
from app.services.identity_providers import ProviderUnavailable, get_identity_provider, get_otp_provider
from app.services.phone_verification import (
    organization_contact_phone_verification,
    phone_verification,
)
from app.services.relief_operations import organization_operationally_eligible

router = APIRouter(prefix="/identity", tags=["Identity Verification"])
PUBLIC_ROLES = ("CITIZEN", "VOLUNTEER", "NGO", "ORGANIZATION")
OTP_TTL = timedelta(minutes=5)
OTP_COOLDOWN = timedelta(seconds=60)


def deliver_mobile_otp(phone: str, code: str) -> str:
    return get_otp_provider().send_code(phone=phone, code=code)


def _latest_verification(db: Session, user_id: int) -> IdentityVerification | None:
    return (
        db.query(IdentityVerification)
        .filter(IdentityVerification.user_id == user_id)
        .order_by(IdentityVerification.submitted_at.desc(), IdentityVerification.id.desc())
        .first()
    )


def _identity_is_verified(db: Session, user: User) -> bool:
    current = _latest_verification(db, user.id)
    return bool(current and current.status == "VERIFIED" and not current.is_mock)


def _record_profile_status(db: Session, user: User, status: str) -> None:
    if user.role.upper() == "VOLUNTEER":
        profile = db.query(Volunteer).filter(Volunteer.user_id == user.id).with_for_update().first()
        if profile:
            profile.identity_verification_status = status
            if status != "VERIFIED":
                prior = profile.verification_status
                if prior == "VERIFIED":
                    profile.verification_status = "UNDER_REVIEW"
                    db.add(ProfileVerificationEvent(
                        profile_type="VOLUNTEER", profile_id=profile.id, actor_user_id=user.id,
                        from_status=prior, to_status="UNDER_REVIEW", remarks="Identity status requires renewed review.",
                    ))
                profile.operational_readiness_status = "SUSPENDED" if status == "SUSPENDED" else "NOT_READY"
                profile.availability_status = "UNAVAILABLE"
                profile.verified_at = None
    elif user.role.upper() in {"NGO", "ORGANIZATION"}:
        applicant = db.query(OrganizationApplicant).filter(OrganizationApplicant.user_id == user.id).first()
        if applicant:
            organization = db.query(Organization).filter(Organization.id == applicant.organization_id).with_for_update().first()
            if organization:
                organization.identity_verification_status = status
                if status != "VERIFIED" and organization.verification_status == "VERIFIED":
                    previous = organization.verification_status
                    organization.verification_status = "UNDER_REVIEW"
                    organization.verified_at = None
                    db.add(ProfileVerificationEvent(
                        profile_type="NGO", profile_id=organization.id, actor_user_id=user.id,
                        from_status=previous, to_status="UNDER_REVIEW", remarks="Representative identity status requires renewed review.",
                    ))


def _card_snapshot(db: Session, user: User) -> dict:
    identity = _latest_verification(db, user.id)
    if not user.is_active or not phone_verification(db, user).is_genuine or not identity or identity.status != "VERIFIED" or identity.is_mock:
        raise HTTPException(status_code=403, detail="Current account, mobile, and identity verification are required")
    role = "NGO" if user.role.upper() == "ORGANIZATION" else user.role.upper()
    reference = user.public_reference_id
    affiliation = None
    if role == "CITIZEN":
        profile = db.query(Citizen).filter(Citizen.user_id == user.id).first()
        reference = profile.public_reference_id if profile else None
    elif role == "VOLUNTEER":
        profile = db.query(Volunteer).filter(Volunteer.user_id == user.id).first()
        if not profile or profile.verification_status != "VERIFIED":
            raise HTTPException(status_code=403, detail="Volunteer approval is required")
        reference = profile.public_reference_id
    elif role == "NGO":
        applicant = db.query(OrganizationApplicant).filter(OrganizationApplicant.user_id == user.id).first()
        org = db.query(Organization).filter(Organization.id == applicant.organization_id).first() if applicant else None
        if not org or not organization_operationally_eligible(db, org):
            raise HTTPException(status_code=403, detail="Organization approval and contact verification are required")
        reference = org.public_reference_id
        affiliation = {"public_reference_id": org.public_reference_id, "name": org.name, "verification_status": org.verification_status}
    if not reference:
        raise HTTPException(status_code=403, detail="A permanent ResQNet reference is required")
    return {
        "card_type": "ResQNet Platform Identity Card",
        "public_reference_id": reference,
        "display_name": user.full_name,
        "role": role,
        "verification_status": "VERIFIED",
        "organization": affiliation,
    }


@router.post("/verifications", response_model=IdentityVerificationResponse, status_code=201)
def submit_identity_verification(
    payload: IdentityVerificationCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(*PUBLIC_ROLES)),
):
    enforce_rate_limit(db, request, scope="identity_submission", identity=str(current_user.id), limit=5, block_seconds=1800)
    now = now_utc()
    provider_name = "MANUAL"
    provider_reference = None
    provider_subject_digest = None
    provider_subject_candidates: list[str] = []
    duplicate_of_id = None
    potential_duplicate = False
    metadata = {"mode": "MANUAL_REVIEW"}
    is_mock = False
    status_value = "PENDING"
    retention_until = None
    retention_days = os.getenv("RESQNET_IDENTITY_RETENTION_DAYS", "").strip()
    if retention_days:
        try:
            retention_period = int(retention_days)
            if not 30 <= retention_period <= 3650:
                raise ValueError
            retention_until = now + timedelta(days=retention_period)
        except ValueError as exc:
            raise HTTPException(status_code=503, detail="Configured identity retention period must be between 30 and 3650 days") from exc
    if payload.method == "MOCK":
        try:
            provider = get_identity_provider()
            if provider.name != "MOCK":
                raise ProviderUnavailable("MOCK requests require RESQNET_IDENTITY_PROVIDER=MOCK")
            result = provider.start(identity_type=payload.identity_type, purpose=payload.purpose)
        except ProviderUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        provider_name, provider_reference = result.provider, result.provider_reference
        metadata, is_mock, status_value = result.metadata, result.is_mock, result.status
        if result.stable_subject_reference:
            subject_value = "provider-subject:" + result.stable_subject_reference
            provider_subject_digest = purpose_secret_digest("identity-provider-subject", subject_value)
            provider_subject_candidates = purpose_secret_candidates("identity-provider-subject", subject_value)
    elif payload.method == "PROVIDER_HOSTED":
        try:
            provider = get_identity_provider()
            if provider.name == "MOCK":
                raise ProviderUnavailable("Provider-hosted identity verification is not configured")
            result = provider.start(identity_type=payload.identity_type, purpose=payload.purpose)
        except ProviderUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        provider_name, provider_reference = result.provider, result.provider_reference
        metadata, is_mock, status_value = result.metadata, result.is_mock, result.status
        if result.stable_subject_reference:
            subject_value = "provider-subject:" + result.stable_subject_reference
            provider_subject_digest = purpose_secret_digest("identity-provider-subject", subject_value)
            provider_subject_candidates = purpose_secret_candidates("identity-provider-subject", subject_value)
    if provider_subject_digest:
        duplicate_lock = int(hashlib.sha256(provider_subject_digest.encode()).hexdigest()[:16], 16)
        if duplicate_lock >= 2**63:
            duplicate_lock -= 2**64
        db.execute(text("SELECT pg_advisory_xact_lock(:lock_id)"), {"lock_id": duplicate_lock})
        prior = db.query(IdentityVerification).filter(
            IdentityVerification.provider_subject_digest.in_(provider_subject_candidates)
        ).order_by(IdentityVerification.submitted_at.asc()).first()
        if prior:
            potential_duplicate = True
            duplicate_of_id = prior.id
            status_value = "UNDER_REVIEW"
            metadata = {**metadata, "duplicate_review_required": True}
    verification = IdentityVerification(
        user_id=current_user.id,
        provider=provider_name,
        identity_type=payload.identity_type,
        method=payload.method,
        purpose=payload.purpose.strip(),
        consent_version="resqnet-identity-v1",
        consented_at=now,
        provider_reference=provider_reference,
        provider_subject_digest=provider_subject_digest,
        potential_duplicate=potential_duplicate,
        duplicate_of_id=duplicate_of_id,
        status=status_value,
        is_mock=is_mock,
        result_metadata=metadata,
        submitted_at=now,
        retention_until=retention_until,
    )
    try:
        db.add(verification)
        db.flush()
        db.add(IdentityVerificationEvent(
            verification_id=verification.id, actor_user_id=current_user.id,
            from_status=None, to_status=verification.status, action="SUBMITTED",
        ))
        _record_profile_status(db, current_user, verification.status)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Verification submission conflicts with an existing provider reference") from exc
    db.refresh(verification)
    return verification


@router.get("/verifications/me", response_model=list[IdentityVerificationResponse])
def list_my_verifications(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(*PUBLIC_ROLES)),
):
    return (
        db.query(IdentityVerification)
        .filter(IdentityVerification.user_id == current_user.id)
        .order_by(IdentityVerification.submitted_at.desc(), IdentityVerification.id.desc())
        .all()
    )


@router.post("/mobile-otp", response_model=MobileOTPResponse, status_code=202)
def start_mobile_otp(
    payload: MobileOTPStart,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(*PUBLIC_ROLES)),
):
    enforce_rate_limit(db, request, scope="mobile_otp_start", identity=str(current_user.id), limit=4, window_seconds=3600, block_seconds=3600)
    challenge_lock = int(hashlib.sha256(f"phone-otp:{current_user.id}:{payload.purpose}".encode()).hexdigest()[:16], 16)
    if challenge_lock >= 2**63:
        challenge_lock -= 2**64
    db.execute(text("SELECT pg_advisory_xact_lock(:lock_id)"), {"lock_id": challenge_lock})
    now = now_utc()
    phone_value = "phone:" + current_user.phone.strip()
    phone_hash = purpose_secret_digest("mobile-phone", phone_value)
    previous = (
        db.query(OTPChallenge).filter(
            OTPChallenge.user_id == current_user.id,
            OTPChallenge.purpose == payload.purpose,
        ).order_by(OTPChallenge.created_at.desc(), OTPChallenge.id.desc()).with_for_update().first()
    )
    if previous and previous.resend_after > now:
        raise HTTPException(status_code=429, detail="Wait before requesting another verification code", headers={"Retry-After": str(max(1, int((previous.resend_after - now).total_seconds())))})
    if previous and previous.consumed_at is None:
        previous.consumed_at = now
    code = f"{secrets.randbelow(1_000_000):06d}"
    try:
        delivery = deliver_mobile_otp(current_user.phone, code)
    except ProviderUnavailable as exc:
        db.rollback()
        raise HTTPException(status_code=503, detail="Mobile OTP delivery is not configured") from exc
    challenge = OTPChallenge(
        user_id=current_user.id, purpose=payload.purpose,
        secret_digest="pending", phone_digest=phone_hash,
        attempts=0, max_attempts=5,
        resend_after=now + OTP_COOLDOWN, expires_at=now + OTP_TTL,
        delivery_mode="MOCK" if delivery == "SIMULATED" else "PROVIDER",
    )
    db.add(challenge)
    db.flush()
    challenge.secret_digest = purpose_secret_digest("mobile-otp", f"phone-otp:{challenge.id}:{current_user.id}:{phone_hash}:{code}")
    db.commit()
    return MobileOTPResponse(
        challenge_id=challenge.id,
        status="SIMULATED" if delivery == "SIMULATED" else "SENT",
        delivery_mode=challenge.delivery_mode,
        expires_at=challenge.expires_at,
        resend_after=challenge.resend_after,
    )


@router.post("/mobile-otp/confirm")
def confirm_mobile_otp(
    payload: MobileOTPConfirm,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(*PUBLIC_ROLES)),
):
    enforce_rate_limit(db, request, scope="mobile_otp_confirm", identity=str(current_user.id), limit=12, window_seconds=900, block_seconds=900)
    now = now_utc()
    # Serialize confirmation with administrator manual attestation. Both paths
    # acquire the account row before touching OTP challenges, so a MOCK result
    # cannot race a genuine MANUAL attestation into an ambiguous final state.
    current_user = db.query(User).filter(User.id == current_user.id).with_for_update().first()
    challenge = db.query(OTPChallenge).filter(
        OTPChallenge.id == payload.challenge_id,
        OTPChallenge.user_id == current_user.id,
        OTPChallenge.purpose == "PHONE_VERIFICATION",
    ).with_for_update().first()
    if challenge is None or challenge.consumed_at is not None or challenge.expires_at <= now or challenge.attempts >= challenge.max_attempts:
        raise HTTPException(status_code=400, detail="Verification code is invalid or expired")
    phone_value = "phone:" + current_user.phone.strip()
    matching_phone_digest = next(
        (candidate for candidate in purpose_secret_candidates("mobile-phone", phone_value)
         if hmac.compare_digest(challenge.phone_digest, candidate)),
        None,
    )
    expected_value = (
        f"phone-otp:{challenge.id}:{current_user.id}:{matching_phone_digest}:{payload.code}"
        if matching_phone_digest is not None else "invalid-phone-otp-context"
    )
    if matching_phone_digest is None or not verify_purpose_secret_digest("mobile-otp", expected_value, challenge.secret_digest):
        challenge.attempts += 1
        if challenge.attempts >= challenge.max_attempts:
            challenge.consumed_at = now
        db.commit()
        raise HTTPException(status_code=400, detail="Verification code is invalid or expired")
    challenge.consumed_at = now
    current_user.phone_verified_at = now
    db.add(AuditLog(
        user_id=current_user.id,
        action="MOBILE_PHONE_VERIFIED",
        entity_type="USER",
        entity_id=current_user.id,
        description=f"Account mobile verification completed; delivery_mode={challenge.delivery_mode}.",
    ))
    applicant = db.query(OrganizationApplicant).filter(OrganizationApplicant.user_id == current_user.id).first()
    if applicant:
        organization = db.query(Organization).filter(Organization.id == applicant.organization_id).first()
        if organization and organization.contact_phone.strip() == current_user.phone.strip():
            organization.contact_verified_at = now
    db.commit()
    if challenge.delivery_mode == "MOCK":
        return {"status": "MOCK", "phone_verification_status": "MOCK", "genuine": False, "phone_verified_at": now}
    return {"status": "VERIFIED", "phone_verification_status": "PROVIDER", "genuine": True, "phone_verified_at": now}


@router.get("/admin/queue")
def admin_verification_queue(
    status_filter: str = "OPEN",
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("ADMIN")),
):
    allowed_statuses = {"PENDING", "UNDER_REVIEW", "ON_HOLD", "VERIFIED", "REJECTED", "SUSPENDED"}
    normalized_filter = status_filter.upper()
    if normalized_filter != "OPEN" and normalized_filter not in allowed_statuses:
        raise HTTPException(status_code=422, detail="Unsupported identity review filter")
    status_values = ["PENDING", "UNDER_REVIEW", "ON_HOLD"] if normalized_filter == "OPEN" else [normalized_filter]
    rows = (
        db.query(IdentityVerification, User.public_reference_id, User.role)
        .join(User, User.id == IdentityVerification.user_id)
        .filter(IdentityVerification.status.in_(status_values))
        .order_by(IdentityVerification.submitted_at.asc())
        .all()
    )
    result = []
    for record, user_ref, role in rows:
        role_value = role.upper()
        profile_reference = user_ref
        if role_value == "CITIZEN":
            profile = db.query(Citizen).filter(Citizen.user_id == record.user_id).first()
            profile_reference = profile.public_reference_id if profile else profile_reference
        elif role_value == "VOLUNTEER":
            profile = db.query(Volunteer).filter(Volunteer.user_id == record.user_id).first()
            profile_reference = profile.public_reference_id if profile else profile_reference
        elif role_value in {"NGO", "ORGANIZATION"}:
            applicant = db.query(OrganizationApplicant).filter(OrganizationApplicant.user_id == record.user_id).first()
            organization = db.get(Organization, applicant.organization_id) if applicant else None
            profile_reference = organization.public_reference_id if organization else profile_reference
        result.append({
        "verification_id": record.id,
        "user_reference_id": profile_reference,
        "role": "NGO" if role.upper() == "ORGANIZATION" else role,
        "identity_type": record.identity_type,
        "method": record.method,
        "status": record.status,
        "submitted_at": record.submitted_at,
        "is_mock": record.is_mock,
        "potential_duplicate": record.potential_duplicate,
        })
    return result


@router.patch("/admin/verifications/{verification_id}")
def review_identity_verification(
    verification_id: int,
    payload: IdentityVerificationReview,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("ADMIN")),
):
    record = db.query(IdentityVerification).filter(IdentityVerification.id == verification_id).with_for_update().first()
    if record is None:
        raise HTTPException(status_code=404, detail="Verification record not found")
    if payload.status not in IDENTITY_TRANSITIONS.get(record.status, set()):
        raise HTTPException(status_code=409, detail="That verification status transition is not allowed")
    try:
        require_review_reason(payload.status, payload.remarks)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if record.is_mock and payload.status == "VERIFIED":
        raise HTTPException(status_code=409, detail="Synthetic MOCK verifications cannot be marked as verified")
    if payload.status == "VERIFIED" and record.method == "MANUAL":
        if not payload.manual_evidence_reviewed or not payload.manual_evidence_type:
            raise HTTPException(status_code=422, detail="Manual identity approval requires an explicit in-person evidence attestation")
        expected_evidence = "ALTERNATIVE_GOVERNMENT_ID_IN_PERSON" if record.identity_type == "ALTERNATIVE" else "GOVERNMENT_PHOTO_ID_IN_PERSON"
        if payload.manual_evidence_type != expected_evidence:
            raise HTTPException(status_code=422, detail="The attested document type must match the identity submission")
    elif payload.manual_evidence_reviewed or payload.manual_evidence_type:
        raise HTTPException(status_code=422, detail="Manual evidence attestation is valid only when approving a MANUAL submission")
    previous = record.status
    now = now_utc()
    record.status = payload.status
    record.under_review_at = now if payload.status == "UNDER_REVIEW" else record.under_review_at
    record.verified_at = now if payload.status == "VERIFIED" else None
    record.reviewed_by_id = current_user.id
    record.administrator_remarks = payload.remarks
    _record_profile_status(db, db.query(User).filter(User.id == record.user_id).first(), payload.status)
    action = "ADMIN_MANUAL_IDENTITY_ATTESTATION" if record.method == "MANUAL" and payload.status == "VERIFIED" else "ADMIN_REVIEW"
    event_remarks = payload.remarks
    if action == "ADMIN_MANUAL_IDENTITY_ATTESTATION":
        event_remarks = f"Evidence type: {payload.manual_evidence_type}. {payload.remarks or ''}".strip()
    review_event = IdentityVerificationEvent(
        verification_id=record.id, actor_user_id=current_user.id,
        from_status=previous, to_status=payload.status, action=action, remarks=event_remarks,
    )
    db.add(review_event)
    db.add(AuditLog(user_id=current_user.id, action="IDENTITY_REVIEW_DECIDED", entity_type="IDENTITY_VERIFICATION", entity_id=record.id,
                    description=f"Identity review changed from {previous} to {payload.status}."))
    db.flush()
    subject = db.get(User, record.user_id)
    if subject and subject.is_active:
        create_notification(db, user_id=subject.id, event_key=f"identity-review:{review_event.id}",
                            notification_type="ACCOUNT_REVIEW", title="Identity review updated",
                            message=(payload.remarks.strip() if payload.remarks else f"Your identity review is now {payload.status.replace('_', ' ').lower()}.") )
    db.commit()
    return {"verification_id": record.id, "status": record.status, "verified_at": record.verified_at}


@router.post("/admin/manual-phone-verifications")
def manually_verify_responder_phone(
    payload: ManualPhoneVerificationRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("ADMIN")),
):
    """Record an administrator-witnessed phone-control check; never treats MOCK OTP as genuine."""
    reference = payload.public_reference_id
    if reference.startswith("RSQ-VOL-"):
        profile = db.query(Volunteer).filter(Volunteer.public_reference_id == reference).first()
        user = db.query(User).filter(User.id == profile.user_id).with_for_update().first() if profile else None
        # Lock the user before profile rows, matching OTP confirmation's lock
        # order and avoiding deadlocks while both paths serialize verification.
        profile = db.query(Volunteer).filter(Volunteer.public_reference_id == reference).with_for_update().first() if user else profile
        organization = None
    else:
        organization = db.query(Organization).filter(Organization.public_reference_id == reference).first()
        applicant = db.query(OrganizationApplicant).filter(OrganizationApplicant.organization_id == organization.id).first() if organization else None
        user = db.query(User).filter(User.id == applicant.user_id).with_for_update().first() if applicant else None
        organization = db.query(Organization).filter(Organization.public_reference_id == reference).with_for_update().first() if user else organization
    profile_missing = reference.startswith("RSQ-VOL-") and profile is None
    organization_missing = reference.startswith("RSQ-NGO-") and organization is None
    if profile_missing or organization_missing:
        raise HTTPException(status_code=404, detail="Responder reference not found")
    if user is None or not user.is_active or not user.phone:
        raise HTTPException(status_code=409, detail="An active responder with a registered phone is required")
    expected_roles = {"VOLUNTEER"} if reference.startswith("RSQ-VOL-") else {"NGO", "ORGANIZATION"}
    if user.role.upper() not in expected_roles:
        raise HTTPException(status_code=409, detail="The responder profile is not linked to an eligible account role")
    if reference.startswith("RSQ-VOL-") and payload.target != "RESPONDER_PHONE":
        raise HTTPException(status_code=422, detail="Volunteer manual phone verification must target the responder's own phone")
    if payload.target == "RESPONDER_PHONE":
        previous_phone_state = phone_verification(db, user)
        if previous_phone_state.is_genuine:
            raise HTTPException(status_code=409, detail="The responder phone already has genuine verification provenance")
        target_phone = user.phone
    else:
        if organization is None or not organization.contact_phone:
            raise HTTPException(status_code=409, detail="An organization contact phone is required")
        previous_contact_state = organization_contact_phone_verification(db, organization, user)
        if previous_contact_state.is_genuine:
            raise HTTPException(status_code=409, detail="The organization contact phone already has genuine verification provenance")
        target_phone = organization.contact_phone
    if payload.evidence_type == "IN_PERSON_DEVICE_CONTROL":
        basis = "administrator witnessed the account holder demonstrate control of the target registered device in person"
    else:
        basis = "administrator completed a callback to the target registered number using a separately obtained trusted contact channel"
    now = now_utc()
    same_registered_phone = organization is not None and organization.contact_phone.strip() == target_phone.strip()
    if payload.target == "RESPONDER_PHONE":
        user.phone_verified_at = now
        if same_registered_phone:
            organization.contact_verified_at = now
    else:
        organization.contact_verified_at = now
        if same_registered_phone and user.phone.strip() == target_phone.strip():
            user.phone_verified_at = now
    # A manual attestation supersedes any outstanding OTP challenge; no code is logged or retained here.
    if payload.target == "RESPONDER_PHONE" or user.phone.strip() == target_phone.strip():
        db.query(OTPChallenge).filter(
            OTPChallenge.user_id == user.id,
            OTPChallenge.purpose == "PHONE_VERIFICATION",
            OTPChallenge.consumed_at.is_(None),
        ).update({OTPChallenge.consumed_at: now}, synchronize_session=False)
    audit_action = "RESPONDER_PHONE_MANUALLY_VERIFIED" if payload.target == "RESPONDER_PHONE" else "ORGANIZATION_CONTACT_PHONE_MANUALLY_VERIFIED"
    db.add(AuditLog(
        user_id=current_user.id,
        action=audit_action,
        entity_type="USER" if payload.target == "RESPONDER_PHONE" else "ORGANIZATION",
        entity_id=user.id if payload.target == "RESPONDER_PHONE" else organization.id,
        description=f"Manual phone-control attestation ({payload.evidence_type}); {basis}.",
    ))
    # If one witnessed device represents both the NGO applicant and its contact
    # number, retain a distinct user-level provenance record for the applicant.
    if payload.target == "ORGANIZATION_CONTACT_PHONE" and same_registered_phone and user.phone.strip() == target_phone.strip():
        db.add(AuditLog(
            user_id=current_user.id,
            action="RESPONDER_PHONE_MANUALLY_VERIFIED",
            entity_type="USER",
            entity_id=user.id,
            description=f"Manual representative phone-control attestation ({payload.evidence_type}); same registered device as the organization contact.",
        ))
    db.commit()
    return {"public_reference_id": reference, "target": payload.target, "status": "MANUALLY_VERIFIED", "verified_at": now}


@router.get("/admin/verifications/{verification_id}/events")
def identity_verification_history(
    verification_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("ADMIN")),
):
    if db.query(IdentityVerification.id).filter(IdentityVerification.id == verification_id).first() is None:
        raise HTTPException(status_code=404, detail="Verification record not found")
    events = db.query(IdentityVerificationEvent).filter(
        IdentityVerificationEvent.verification_id == verification_id
    ).order_by(IdentityVerificationEvent.created_at.asc(), IdentityVerificationEvent.id.asc()).all()
    return [{"from_status": event.from_status, "to_status": event.to_status, "action": event.action,
             "remarks": event.remarks, "created_at": event.created_at} for event in events]


@router.get("/admin/profile-events")
def profile_verification_history(
    profile_type: str,
    profile_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("ADMIN")),
):
    normalized = profile_type.upper()
    if normalized not in {"VOLUNTEER", "NGO"} or profile_id <= 0:
        raise HTTPException(status_code=422, detail="A valid profile type and reference are required")
    events = db.query(ProfileVerificationEvent).filter(
        ProfileVerificationEvent.profile_type == normalized,
        ProfileVerificationEvent.profile_id == profile_id,
    ).order_by(ProfileVerificationEvent.created_at.desc(), ProfileVerificationEvent.id.desc()).limit(100).all()
    return [{"from_status": event.from_status, "to_status": event.to_status, "remarks": event.remarks,
             "created_at": event.created_at} for event in events]


@router.post("/admin/retention/purge")
def purge_expired_verification_metadata(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("ADMIN")),
):
    """Minimize expired verification metadata while preserving status history."""
    now = now_utc()
    expired = db.query(IdentityVerification).filter(
        IdentityVerification.retention_until.isnot(None),
        IdentityVerification.retention_until <= now,
        IdentityVerification.retention_purged_at.is_(None),
    ).with_for_update().all()
    for record in expired:
        record.provider_reference = None
        record.provider_subject_digest = None
        record.identifier_digest = None
        record.masked_identifier = None
        record.result_metadata = {"retention": "PURGED"}
        record.duplicate_of_id = None
        record.potential_duplicate = False
        record.retention_purged_at = now
        db.add(IdentityVerificationEvent(
            verification_id=record.id, actor_user_id=current_user.id,
            from_status=record.status, to_status=record.status, action="RETENTION_PURGE",
        ))
    expired_challenges = db.query(OTPChallenge).filter(
        OTPChallenge.expires_at <= now,
    ).delete(synchronize_session=False)
    expired_cards = db.query(IdentityCardToken).filter(
        (IdentityCardToken.expires_at <= now) | IdentityCardToken.revoked_at.isnot(None),
    ).delete(synchronize_session=False)
    db.commit()
    return {"verification_records_minimized": len(expired), "expired_otp_challenges_removed": expired_challenges, "expired_or_revoked_card_tokens_removed": expired_cards}


@router.post("/webhooks/{provider}")
async def identity_provider_webhook(
    provider: str,
    request: Request,
    db: Session = Depends(get_db),
    event_id: str = Header(alias="X-ResQNet-Webhook-Id"),
    timestamp: str = Header(alias="X-ResQNet-Webhook-Timestamp"),
    signature: str = Header(alias="X-ResQNet-Webhook-Signature"),
):
    provider = provider.strip().upper()
    configured_provider = os.getenv("RESQNET_IDENTITY_PROVIDER", "MOCK").strip().upper()
    environment = os.getenv("RESQNET_ENVIRONMENT", "development").strip().lower()
    secret = os.getenv("IDENTITY_WEBHOOK_SECRET", "")
    if provider != configured_provider or (provider == "MOCK" and environment in {"prod", "production"}):
        raise HTTPException(status_code=404, detail="Webhook provider is unavailable")
    body = await request.body()
    try:
        event = IdentityWebhookPayload.model_validate_json(body)
        if event.event_id != event_id:
            raise InvalidWebhook("Webhook event IDs do not match")
        event_digest, payload_digest = validate_webhook_signature(
            secret=secret, event_id=event_id, timestamp=timestamp,
            body=body, signature=signature,
        )
    except (ValueError, InvalidWebhook):
        raise HTTPException(status_code=401, detail="Webhook authentication failed")
    event_key = f"identity-webhook:{provider}:{event_id}"
    hashed_event_id = purpose_secret_digest("identity-webhook-event", event_key)
    event_key_candidates = purpose_secret_candidates("identity-webhook-event", event_key)
    existing = db.query(IdentityWebhookEvent).filter(IdentityWebhookEvent.event_id_digest.in_(event_key_candidates)).with_for_update().first()
    if existing:
        if existing.payload_digest != payload_digest or event_digest != hashlib.sha256(event_id.encode()).hexdigest():
            raise HTTPException(status_code=409, detail="Webhook event identifier was already used")
        return {"accepted": True, "duplicate": True}
    record = db.query(IdentityVerification).filter(
        IdentityVerification.provider == provider,
        IdentityVerification.provider_reference == event.provider_reference,
    ).with_for_update().first()
    if record is None or record.is_mock:
        raise HTTPException(status_code=404, detail="Verification event target is unavailable")
    if event.status not in IDENTITY_TRANSITIONS.get(record.status, set()):
        raise HTTPException(status_code=409, detail="Verification status transition is not allowed")
    previous = record.status
    record.status = event.status
    record.verified_at = now_utc() if event.status == "VERIFIED" else None
    record.under_review_at = now_utc() if event.status == "UNDER_REVIEW" else record.under_review_at
    db.add(IdentityWebhookEvent(provider=provider, event_id_digest=hashed_event_id, payload_digest=payload_digest))
    db.add(IdentityVerificationEvent(
        verification_id=record.id, actor_user_id=None,
        from_status=previous, to_status=event.status, action="PROVIDER_WEBHOOK",
    ))
    user = db.query(User).filter(User.id == record.user_id).first()
    if user:
        _record_profile_status(db, user, event.status)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = db.query(IdentityWebhookEvent).filter(IdentityWebhookEvent.event_id_digest.in_(event_key_candidates)).first()
        if existing and existing.payload_digest == payload_digest:
            return {"accepted": True, "duplicate": True}
        raise HTTPException(status_code=409, detail="Webhook event conflicts with an existing event")
    return {"accepted": True, "duplicate": False}


@router.post("/cards", status_code=201)
def issue_identity_card(
    payload: IdentityCardTokenRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    card = _card_snapshot(db, current_user)
    now = now_utc()
    expires = now + timedelta(seconds=payload.lifetime_seconds)
    jti = secrets.token_urlsafe(32)
    token = create_token({"jti": jti, "scope": "resqnet_identity_card"}, token_type="identity_card", lifetime=timedelta(seconds=payload.lifetime_seconds))
    db.add(IdentityCardToken(jti_digest=purpose_secret_digest("identity-card-jti", "identity-card:" + jti), user_id=current_user.id, expires_at=expires))
    db.commit()
    return {**card, "issued_at": now, "qr_token": token, "expires_at": expires}


@router.post("/cards/verify", response_model=IdentityCardVerificationResponse)
def verify_identity_card(
    payload: IdentityCardRevokeRequest,
    db: Session = Depends(get_db),
):
    try:
        claims = decode_access_token(payload.qr_token)
        if claims.get("token_type") != "identity_card" or claims.get("scope") != "resqnet_identity_card":
            raise ValueError("Wrong token type")
        jti = claims["jti"]
    except (JWTError, KeyError, TypeError, ValueError):
        return IdentityCardVerificationResponse(valid=False)
    token_record = db.query(IdentityCardToken).filter(IdentityCardToken.jti_digest.in_(purpose_secret_candidates("identity-card-jti", "identity-card:" + jti))).first()
    now = now_utc()
    if token_record is None or token_record.revoked_at is not None or token_record.expires_at <= now:
        return IdentityCardVerificationResponse(valid=False)
    user = db.query(User).filter(User.id == token_record.user_id, User.is_active.is_(True)).first()
    if user is None:
        return IdentityCardVerificationResponse(valid=False)
    try:
        card = _card_snapshot(db, user)
    except HTTPException:
        return IdentityCardVerificationResponse(valid=False)
    return IdentityCardVerificationResponse(valid=True, **card, issued_at=token_record.created_at)


@router.post("/cards/revoke")
def revoke_identity_card(
    payload: IdentityCardRevokeRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        claims = decode_access_token(payload.qr_token)
        if claims.get("token_type") != "identity_card" or claims.get("scope") != "resqnet_identity_card":
            raise ValueError("Wrong token type")
        jti = claims["jti"]
    except (JWTError, KeyError, TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Identity card token is invalid")
    record = db.query(IdentityCardToken).filter(IdentityCardToken.jti_digest.in_(purpose_secret_candidates("identity-card-jti", "identity-card:" + jti))).with_for_update().first()
    if record is None or (record.user_id != current_user.id and current_user.role.upper() != "ADMIN"):
        raise HTTPException(status_code=404, detail="Identity card token not found")
    if record.revoked_at is None:
        record.revoked_at = now_utc()
        db.commit()
    return {"revoked": True}
