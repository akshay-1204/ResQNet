
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from app.database.db import get_db
from app.models.models import (Allocation, Volunteer, User, IdentityVerification, ProfileVerificationEvent, AuditLog,
    DisasterEvent, VolunteerDisasterAvailability, VolunteerAffiliation, Organization, Assignment)
from app.services.identity import IDENTITY_TRANSITIONS, now_utc, require_review_reason
from app.services.notification_service import create_notification
from app.services.disaster_operations import allows_support_offers
from app.services.relief_operations import (
    volunteer_operational_eligibility_blockers,
    volunteer_operationally_eligible,
)
from app.services.phone_verification import phone_verification
from app.schemas.relief_operations import VolunteerAvailabilityCreate, VolunteerAvailabilityUpdate, AffiliationConsentCreate
from app.schemas.volunteer import (
    VolunteerCreate,
    VolunteerUpdate,
    VolunteerVerificationUpdate,
    VolunteerResponse
)
from app.core.dependencies import require_roles

router = APIRouter(
    prefix="/volunteers",
    tags=["Volunteers"]
)


# 1. Create volunteer profile
@router.post(
    "/",
    response_model=VolunteerResponse,
    status_code=status.HTTP_201_CREATED
)
def create_volunteer(
    payload: VolunteerCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("VOLUNTEER"))
):
    existing_profile = db.query(Volunteer).filter(
        Volunteer.user_id == current_user.id
    ).first()

    if existing_profile:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Volunteer profile already exists"
        )

    volunteer = Volunteer(
        user_id=current_user.id,
        # NGO affiliation requires separate volunteer consent and organization approval.
        organization_id=None,
        skills=payload.skills,
        training_details=payload.training_details,
        certifications=payload.certifications,
        operational_areas=payload.operational_areas,
    )

    try:
        db.add(volunteer)
        db.commit()
        db.refresh(volunteer)
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Could not create volunteer profile. Check organization details."
        )

    return volunteer


@router.post("/me/disaster-availability", status_code=201)
def declare_disaster_availability(payload: VolunteerAvailabilityCreate, db: Session = Depends(get_db), current_user: User = Depends(require_roles("VOLUNTEER"))):
    volunteer = db.query(Volunteer).filter(Volunteer.user_id == current_user.id).with_for_update().first()
    if not volunteer:
        raise HTTPException(status_code=404, detail="Volunteer profile not found")
    blockers = volunteer_operational_eligibility_blockers(db, volunteer)
    if blockers:
        # This is an eligibility conflict, not an RBAC denial. Stable codes are
        # translated by the frontend through a fixed, user-safe allowlist.
        raise HTTPException(status_code=409, detail={
            "code": "VOLUNTEER_OPERATIONAL_ELIGIBILITY_INCOMPLETE",
            "missing": blockers,
        })
    disaster = db.get(DisasterEvent, payload.disaster_id)
    if not disaster or not allows_support_offers(disaster):
        raise HTTPException(status_code=409, detail="Disaster is not accepting new availability declarations")
    existing = db.query(VolunteerDisasterAvailability).filter_by(volunteer_id=volunteer.id, disaster_id=disaster.id).with_for_update().first()
    if existing:
        raise HTTPException(status_code=409, detail="Availability has already been declared for this disaster")
    row = VolunteerDisasterAvailability(volunteer_id=volunteer.id, disaster_id=disaster.id, **payload.model_dump(exclude={"disaster_id"}))
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


@router.get("/me/disaster-availability")
def list_my_disaster_availability(db: Session = Depends(get_db), current_user: User = Depends(require_roles("VOLUNTEER"))):
    volunteer = db.query(Volunteer).filter_by(user_id=current_user.id).with_for_update().first()
    if not volunteer:
        raise HTTPException(status_code=404, detail="Volunteer profile not found")
    return db.query(VolunteerDisasterAvailability).filter_by(volunteer_id=volunteer.id).order_by(VolunteerDisasterAvailability.declared_at.desc()).all()


@router.patch("/me/disaster-availability/{disaster_id}")
def update_my_disaster_availability(disaster_id: int, payload: VolunteerAvailabilityUpdate, db: Session = Depends(get_db), current_user: User = Depends(require_roles("VOLUNTEER"))):
    volunteer = db.query(Volunteer).filter_by(user_id=current_user.id).first()
    row = db.query(VolunteerDisasterAvailability).filter_by(volunteer_id=volunteer.id if volunteer else -1, disaster_id=disaster_id).with_for_update().first()
    if not row:
        raise HTTPException(status_code=404, detail="Availability declaration not found")
    if payload.status == "AVAILABLE":
        disaster = db.get(DisasterEvent, disaster_id)
        if not disaster or not allows_support_offers(disaster) or not volunteer_operationally_eligible(db, volunteer):
            raise HTTPException(status_code=409, detail="Volunteer or disaster is not eligible for availability")
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(row, key, value)
    db.commit()
    db.refresh(row)
    return row


@router.post("/me/affiliations", status_code=201)
def consent_to_organization_affiliation(payload: AffiliationConsentCreate, db: Session = Depends(get_db), current_user: User = Depends(require_roles("VOLUNTEER"))):
    volunteer = db.query(Volunteer).filter_by(user_id=current_user.id).with_for_update().first()
    organization = db.get(Organization, payload.organization_id)
    if not volunteer or not organization:
        raise HTTPException(status_code=404, detail="Volunteer or organization not found")
    existing = db.query(VolunteerAffiliation).filter(
        VolunteerAffiliation.volunteer_id == volunteer.id,
        VolunteerAffiliation.organization_id == organization.id,
        VolunteerAffiliation.status.in_(["CONSENTED", "APPROVED"]),
    ).first()
    if existing:
        raise HTTPException(status_code=409, detail="Affiliation consent or an active affiliation already exists")
    row = VolunteerAffiliation(volunteer_id=volunteer.id, organization_id=organization.id, status="CONSENTED")
    db.add(row)
    db.commit()
    db.refresh(row)
    return {"id": row.id, "status": row.status, "organization_reference": organization.public_reference_id}


@router.post("/me/affiliations/{affiliation_id}/end")
def end_my_affiliation(affiliation_id: int, db: Session = Depends(get_db), current_user: User = Depends(require_roles("VOLUNTEER"))):
    volunteer = db.query(Volunteer).filter_by(user_id=current_user.id).with_for_update().first()
    row = db.query(VolunteerAffiliation).filter_by(id=affiliation_id, volunteer_id=volunteer.id if volunteer else -1).with_for_update().first()
    if not volunteer or not row or row.status != "APPROVED":
        raise HTTPException(status_code=404, detail="Active affiliation not found")
    active = db.query(Assignment.id).filter(Assignment.volunteer_id == volunteer.id,
        Assignment.status.in_(["ASSIGNED", "ACCEPTED", "IN_PROGRESS", "PARTIALLY_COMPLETED"])).first()
    if active:
        raise HTTPException(status_code=409, detail="Affiliation cannot end while active assignments require resolution")
    row.status, row.effective_until, row.ended_reason = "ENDED", now_utc(), "Ended at volunteer request"
    volunteer.organization_id = None
    db.commit()
    return {"id": row.id, "status": row.status, "effective_until": row.effective_until}


# 2. Get all volunteers
@router.get(
    "/",
    response_model=list[VolunteerResponse]
)
def get_all_volunteers(
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    )
):
    rows = db.query(Volunteer, User).join(User, User.id == Volunteer.user_id).all()
    result = []
    for volunteer, user in rows:
        payload = VolunteerResponse.model_validate(volunteer).model_dump()
        phone_proof = phone_verification(db, user)
        payload["phone_verified"] = phone_proof.is_genuine
        payload["phone_verification_status"] = phone_proof.status
        payload["phone_verification_method"] = phone_proof.status if phone_proof.is_genuine else None
        latest_identity = db.query(IdentityVerification).filter(
            IdentityVerification.user_id == volunteer.user_id
        ).order_by(IdentityVerification.submitted_at.desc(), IdentityVerification.id.desc()).first()
        payload["identity_verification_status"] = latest_identity.status if latest_identity else "PENDING"
        payload["identity_verified_genuine"] = bool(latest_identity and latest_identity.status == "VERIFIED" and not latest_identity.is_mock)
        payload["identity_verification_method"] = latest_identity.method if latest_identity else None
        payload["identity_verification_is_mock"] = latest_identity.is_mock if latest_identity else None
        result.append(payload)
    return result


# 3. Get my volunteer profile
@router.get(
    "/me",
    response_model=VolunteerResponse
)
def get_my_volunteer_profile(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("VOLUNTEER"))
):
    volunteer = db.query(Volunteer).filter(
        Volunteer.user_id == current_user.id
    ).first()

    if not volunteer:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Volunteer profile not found"
        )

    payload = VolunteerResponse.model_validate(volunteer).model_dump()
    proof = phone_verification(db, current_user)
    payload["phone_verified"] = proof.is_genuine
    payload["phone_verification_status"] = proof.status
    payload["phone_verification_method"] = proof.status if proof.is_genuine else None
    latest_identity = db.query(IdentityVerification).filter(
        IdentityVerification.user_id == current_user.id
    ).order_by(IdentityVerification.submitted_at.desc(), IdentityVerification.id.desc()).first()
    payload["identity_verification_status"] = latest_identity.status if latest_identity else "PENDING"
    payload["identity_verified_genuine"] = bool(
        latest_identity and latest_identity.status == "VERIFIED" and not latest_identity.is_mock
    )
    payload["identity_verification_method"] = latest_identity.method if latest_identity else None
    payload["identity_verification_is_mock"] = latest_identity.is_mock if latest_identity else None
    return payload


# 4. Get volunteer by ID
@router.get(
    "/{volunteer_id}",
    response_model=VolunteerResponse
)
def get_volunteer_by_id(
    volunteer_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    )
):
    volunteer = db.query(Volunteer).filter(
        Volunteer.id == volunteer_id
    ).with_for_update().first()

    if not volunteer:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Volunteer not found"
        )

    return volunteer


# 5. Update my volunteer profile
@router.put(
    "/me",
    response_model=VolunteerResponse
)
def update_my_volunteer_profile(
    payload: VolunteerUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("VOLUNTEER"))
):
    volunteer = db.query(Volunteer).filter(
        Volunteer.user_id == current_user.id
    ).first()

    if not volunteer:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Volunteer profile not found"
        )

    # Volunteers can update skills and training details only.
    update_data = payload.model_dump(
        exclude_unset=True,
        exclude_none=True
    )

    update_data.pop("organization_id", None)
    update_data.pop("availability_status", None)

    profile_changed = any(getattr(volunteer, field) != value for field, value in update_data.items())
    previous_status = volunteer.verification_status
    for field, value in update_data.items():
        setattr(volunteer, field, value)
    if profile_changed:
        volunteer.availability_status = "UNAVAILABLE"
        volunteer.operational_readiness_status = "NOT_READY"
        if volunteer.verification_status == "VERIFIED":
            volunteer.verification_status = "UNDER_REVIEW"
            volunteer.verified_at = None
            db.add(ProfileVerificationEvent(
                profile_type="VOLUNTEER", profile_id=volunteer.id, actor_user_id=current_user.id,
                from_status=previous_status, to_status="UNDER_REVIEW", remarks="Volunteer qualifications or operational areas changed; administrator review is required.",
            ))

    db.commit()
    db.refresh(volunteer)

    return volunteer


# 6. Update my availability
@router.patch(
    "/me/availability",
    response_model=VolunteerResponse
)
def update_my_availability(
    payload: VolunteerUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("VOLUNTEER"))
):
    if payload.availability_status is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="availability_status is required"
        )

    volunteer = db.query(Volunteer).filter(
        Volunteer.user_id == current_user.id
    ).with_for_update().first()

    if not volunteer:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Volunteer profile not found"
        )

    if payload.availability_status == "ON_DUTY":
        raise HTTPException(status_code=409, detail="ON_DUTY is set only by an authorized assignment workflow")

    active_assignment = db.query(Allocation.id).filter(
        Allocation.volunteer_id == volunteer.id,
        Allocation.status.in_(["APPROVED", "IN_PROGRESS"]),
    ).first()
    if active_assignment and payload.availability_status != "ON_DUTY":
        raise HTTPException(status_code=409, detail="Availability cannot change while assigned to an active allocation")

    if payload.availability_status == "AVAILABLE":
        blockers = volunteer_operational_eligibility_blockers(
            db, volunteer, require_global_availability=False
        )
        if blockers:
            raise HTTPException(status_code=409, detail={
                "code": "VOLUNTEER_OPERATIONAL_ELIGIBILITY_INCOMPLETE",
                "missing": blockers,
            })
    volunteer.availability_status = payload.availability_status

    db.commit()
    db.refresh(volunteer)

    return volunteer


# 7. Admin verifies or rejects volunteer
@router.patch(
    "/{volunteer_id}/verification",
    response_model=VolunteerResponse
)
def update_volunteer_verification(
    volunteer_id: int,
    payload: VolunteerVerificationUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("ADMIN"))
):
    volunteer = db.query(Volunteer).filter(
        Volunteer.id == volunteer_id
    ).first()

    if not volunteer:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Volunteer not found"
        )

    previous = volunteer.verification_status
    if payload.verification_status == previous or payload.verification_status not in IDENTITY_TRANSITIONS.get(previous, set()):
        raise HTTPException(status_code=409, detail="That volunteer status transition is not allowed")
    try:
        require_review_reason(payload.verification_status, payload.remarks)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    user = db.get(User, volunteer.user_id)
    latest_identity = db.query(IdentityVerification).filter(
        IdentityVerification.user_id == volunteer.user_id
    ).order_by(IdentityVerification.submitted_at.desc(), IdentityVerification.id.desc()).first()
    if payload.verification_status == "VERIFIED" and (
        user is None or not phone_verification(db, user).is_genuine
        or volunteer.identity_verification_status != "VERIFIED"
        or latest_identity is None or latest_identity.is_mock or latest_identity.status != "VERIFIED"
    ):
        raise HTTPException(status_code=409, detail="Verified mobile and a non-MOCK identity review are required before volunteer approval")
    volunteer.verification_status = payload.verification_status
    volunteer.verified_at = now_utc() if payload.verification_status == "VERIFIED" else None
    volunteer.reviewed_by_id = current_user.id
    volunteer.verification_remarks = payload.remarks
    volunteer.operational_readiness_status = "READY" if payload.verification_status == "VERIFIED" else ("SUSPENDED" if payload.verification_status == "SUSPENDED" else "NOT_READY")
    if payload.verification_status != "VERIFIED":
        volunteer.availability_status = "UNAVAILABLE"
    review_event = ProfileVerificationEvent(
        profile_type="VOLUNTEER", profile_id=volunteer.id, actor_user_id=current_user.id,
        from_status=previous, to_status=volunteer.verification_status, remarks=payload.remarks,
    )
    db.add(review_event)
    db.add(AuditLog(user_id=current_user.id, action="VOLUNTEER_REVIEW_DECIDED", entity_type="VOLUNTEER", entity_id=volunteer.id,
                    description=f"Volunteer review changed from {previous} to {payload.verification_status}."))
    db.flush()
    if user and user.is_active:
        create_notification(db, user_id=user.id, event_key=f"volunteer-review:{review_event.id}",
                            notification_type="ACCOUNT_REVIEW", title="Volunteer profile review updated",
                            message=(payload.remarks.strip() if payload.remarks else f"Your volunteer profile is now {payload.verification_status.replace('_', ' ').lower()}.") )

    db.commit()
    db.refresh(volunteer)

    return volunteer
