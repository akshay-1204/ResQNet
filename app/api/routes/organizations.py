
from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    status
)

from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from app.database.db import get_db
from app.models.models import (Organization, OrganizationApplicant, Inventory, Resource, Vehicle, Volunteer, User, IdentityVerification, ProfileVerificationEvent, AuditLog,
    VolunteerAffiliation, DisasterEvent, DisasterSupportOffer, Assignment)

from app.schemas.organization import (
    OrganizationCreate,
    OrganizationUpdate,
    OrganizationOperationalAreasUpdate,
    OrganizationVerificationUpdate,
    OrganizationResponse
)

from app.core.dependencies import (
    get_current_user,
    require_roles
)
from app.services.identity import IDENTITY_TRANSITIONS, now_utc, require_review_reason
from app.services.disaster_operations import allows_support_offers
from app.services.relief_operations import (
    organization_for_user,
    organization_operational_eligibility_blockers,
    organization_operationally_eligible,
)
from app.services.phone_verification import organization_phone_proofs
from app.services.notification_service import create_notification
from app.schemas.relief_operations import SupportOfferCreate


router = APIRouter(
    prefix="/organizations",
    tags=["Organizations"]
)


# 1. CREATE ORGANIZATION
@router.post(
    "/",
    response_model=OrganizationResponse,
    status_code=status.HTTP_201_CREATED
)
def create_organization(
    payload: OrganizationCreate,
    db: Session = Depends(get_db),
    current_user=Depends(
        require_roles("ADMIN", "ORGANIZATION")
    )
):

    if current_user.role.upper() == "ORGANIZATION":
        applicant = db.get(OrganizationApplicant, current_user.id)
        owned = db.get(Organization, applicant.organization_id) if applicant else None
        if not organization_operationally_eligible(db, owned):
            raise HTTPException(status_code=403, detail="Verified organization account required")

    organization = Organization(
        **payload.model_dump()
    )

    try:
        db.add(organization)
        db.commit()
        db.refresh(organization)

    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Organization registration number already exists"
        )

    return organization


# 2. GET ALL ORGANIZATIONS
@router.get(
    "/",
    response_model=list[OrganizationResponse]
)
def get_organizations(
    db: Session = Depends(get_db),
    current_user=Depends(require_roles("ADMIN", "RELIEF_COORDINATOR"))
):

    organizations = db.query(Organization).all()
    results = []
    for organization in organizations:
        payload = OrganizationResponse.model_validate(organization).model_dump()
        applicant = db.query(OrganizationApplicant).filter(OrganizationApplicant.organization_id == organization.id).first()
        representative = db.get(User, applicant.user_id) if applicant else None
        representative, representative_proof, contact_proof = organization_phone_proofs(db, organization)
        latest_identity = (
            db.query(IdentityVerification)
            .filter(IdentityVerification.user_id == (representative.id if representative else -1))
            .order_by(IdentityVerification.submitted_at.desc(), IdentityVerification.id.desc())
            .first()
        )
        payload["representative_phone_verified"] = representative_proof.is_genuine
        payload["representative_phone_verification_status"] = representative_proof.status
        payload["representative_phone_verification_method"] = representative_proof.status if representative_proof.is_genuine else None
        payload["contact_verification_status"] = contact_proof.status
        payload["contact_verification_method"] = contact_proof.status if contact_proof.is_genuine else None
        payload["identity_verification_status"] = latest_identity.status if latest_identity else "PENDING"
        payload["representative_identity_verification_method"] = latest_identity.method if latest_identity else None
        payload["representative_identity_verification_is_mock"] = latest_identity.is_mock if latest_identity else None
        payload["operational_eligibility_missing"] = organization_operational_eligibility_blockers(db, organization)
        results.append(payload)
    return results


@router.get("/me", response_model=OrganizationResponse)
def get_my_organization(db: Session = Depends(get_db), current_user=Depends(require_roles("ORGANIZATION"))):
    applicant = db.get(OrganizationApplicant, current_user.id)
    organization = db.get(Organization, applicant.organization_id) if applicant else None
    if not organization:
        raise HTTPException(status_code=404, detail="Organization application not found")
    payload = OrganizationResponse.model_validate(organization).model_dump()
    representative, representative_proof, contact_proof = organization_phone_proofs(db, organization)
    latest_identity = (
        db.query(IdentityVerification)
        .filter(IdentityVerification.user_id == (representative.id if representative else -1))
        .order_by(IdentityVerification.submitted_at.desc(), IdentityVerification.id.desc())
        .first()
    )
    payload["representative_phone_verified"] = representative_proof.is_genuine
    payload["representative_phone_verification_status"] = representative_proof.status
    payload["representative_phone_verification_method"] = representative_proof.status if representative_proof.is_genuine else None
    payload["contact_verification_status"] = contact_proof.status
    payload["contact_verification_method"] = contact_proof.status if contact_proof.is_genuine else None
    payload["identity_verification_status"] = latest_identity.status if latest_identity else "PENDING"
    payload["representative_identity_verification_method"] = latest_identity.method if latest_identity else None
    payload["representative_identity_verification_is_mock"] = latest_identity.is_mock if latest_identity else None
    payload["operational_eligibility_missing"] = organization_operational_eligibility_blockers(db, organization)
    return payload


@router.put("/me", response_model=OrganizationResponse)
def update_my_organization(
    payload: OrganizationUpdate,
    db: Session = Depends(get_db),
    current_user=Depends(require_roles("ORGANIZATION")),
):
    """Allow the authenticated NGO representative to complete its own profile.

    Review-sensitive changes return the organization to administrator review;
    changing the organization contact phone invalidates its current proof.
    """
    applicant = db.get(OrganizationApplicant, current_user.id)
    if applicant is None:
        raise HTTPException(status_code=404, detail="Organization application not found")
    organization = db.query(Organization).filter(
        Organization.id == applicant.organization_id
    ).with_for_update().first()
    if organization is None:
        raise HTTPException(status_code=404, detail="Organization application not found")

    changes = payload.model_dump(exclude_unset=True, exclude_none=True)
    changed_fields = {
        key: value for key, value in changes.items()
        if getattr(organization, key) != value
    }
    if not changed_fields:
        return get_my_organization(db, current_user)

    previous_status = organization.verification_status
    contact_phone_changed = (
        "contact_phone" in changed_fields
        and changed_fields["contact_phone"] != organization.contact_phone
    )
    for key, value in changed_fields.items():
        setattr(organization, key, value)

    organization.registration_verification_status = "UNDER_REVIEW"
    if organization.verification_status in {"PENDING", "VERIFIED"}:
        organization.verification_status = "UNDER_REVIEW"
        organization.verified_at = None
    if contact_phone_changed:
        organization.contact_verified_at = None

    event = ProfileVerificationEvent(
        profile_type="NGO", profile_id=organization.id,
        actor_user_id=current_user.id,
        from_status=previous_status,
        to_status=organization.verification_status,
        remarks="Organization profile details changed; administrator review is required.",
    )
    db.add(event)
    db.add(AuditLog(
        user_id=current_user.id, action="NGO_PROFILE_UPDATED",
        entity_type="ORGANIZATION", entity_id=organization.id,
        description="Organization profile details were updated by its authorized representative.",
    ))
    try:
        db.commit()
        db.refresh(organization)
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Organization profile conflicts with an existing record") from exc
    return get_my_organization(db, current_user)


@router.patch("/me/operational-areas", response_model=OrganizationResponse)
def update_my_operational_areas(
    payload: OrganizationOperationalAreasUpdate,
    db: Session = Depends(get_db),
    current_user=Depends(require_roles("ORGANIZATION")),
):
    """Let an NGO maintain its own service areas while requiring review."""
    applicant = db.get(OrganizationApplicant, current_user.id)
    if applicant is None:
        raise HTTPException(status_code=404, detail="Organization application not found")
    organization = db.query(Organization).filter(
        Organization.id == applicant.organization_id
    ).with_for_update().first()
    if organization is None:
        raise HTTPException(status_code=404, detail="Organization application not found")

    areas = payload.operational_areas
    if organization.operational_areas != areas:
        previous_status = organization.verification_status
        organization.operational_areas = areas
        organization.registration_verification_status = "UNDER_REVIEW"
        if organization.verification_status in {"PENDING", "VERIFIED"}:
            organization.verification_status = "UNDER_REVIEW"
            organization.verified_at = None
        db.add(ProfileVerificationEvent(
            profile_type="NGO", profile_id=organization.id,
            actor_user_id=current_user.id, from_status=previous_status,
            to_status=organization.verification_status,
            remarks="Organization operational areas changed; administrator review is required.",
        ))
        db.commit()
        db.refresh(organization)
    return organization


@router.get("/me/overview")
def get_my_organization_overview(
    db: Session = Depends(get_db), current_user=Depends(require_roles("ORGANIZATION"))
):
    """Show verified applicants only their own organization's operational records."""
    applicant = db.get(OrganizationApplicant, current_user.id)
    organization = db.get(Organization, applicant.organization_id) if applicant else None
    if organization is None:
        raise HTTPException(status_code=404, detail="Organization application not found")
    blockers = organization_operational_eligibility_blockers(db, organization)
    if blockers:
        raise HTTPException(status_code=409, detail={
            "code": "ORGANIZATION_OPERATIONAL_ELIGIBILITY_INCOMPLETE", "missing": blockers,
        })
    inventory_rows = (db.query(Inventory, Resource)
                      .join(Resource, Resource.id == Inventory.resource_id)
                      .filter(Inventory.organization_id == organization.id).all())
    vehicles = db.query(Vehicle).filter(Vehicle.organization_id == organization.id).all()
    volunteers = db.query(Volunteer).filter(Volunteer.organization_id == organization.id).all()
    return {
        "organization_id": organization.id,
        "inventory": [{"resource": resource.resource_name, "unit": resource.unit,
                       "available_quantity": item.available_quantity, "reserved_quantity": item.reserved_quantity}
                      for item, resource in inventory_rows],
        "vehicles": [{"id": vehicle.id, "vehicle_type": vehicle.vehicle_type,
                      "seating_capacity": vehicle.seating_capacity, "availability_status": vehicle.availability_status}
                     for vehicle in vehicles],
        "volunteer_count": len(volunteers),
        "verified_volunteer_count": sum(v.verification_status == "VERIFIED" and v.identity_verification_status == "VERIFIED" and v.operational_readiness_status == "READY" for v in volunteers),
    }


@router.post("/me/affiliations/{affiliation_id}/approve")
def approve_volunteer_affiliation(affiliation_id: int, db: Session = Depends(get_db), current_user=Depends(require_roles("ORGANIZATION"))):
    organization = organization_for_user(db, current_user.id, verified=False)
    if not organization:
        raise HTTPException(status_code=404, detail="Organization application not found")
    blockers = organization_operational_eligibility_blockers(db, organization)
    if blockers:
        raise HTTPException(status_code=409, detail={
            "code": "ORGANIZATION_OPERATIONAL_ELIGIBILITY_INCOMPLETE", "missing": blockers,
        })
    row = db.query(VolunteerAffiliation).filter_by(id=affiliation_id, organization_id=organization.id).with_for_update().first()
    if not row or row.status != "CONSENTED":
        raise HTTPException(status_code=404, detail="Pending volunteer consent not found")
    volunteer = db.query(Volunteer).filter_by(id=row.volunteer_id).with_for_update().first()
    if not volunteer or volunteer.organization_id not in (None, organization.id):
        raise HTTPException(status_code=409, detail="Volunteer has another active affiliation or no longer exists")
    row.status, row.approved_by_id, row.approved_at = "APPROVED", current_user.id, now_utc()
    row.effective_from = now_utc()
    volunteer.organization_id = organization.id
    db.commit()
    return {"id": row.id, "status": row.status, "volunteer_reference": volunteer.public_reference_id}


@router.get("/me/affiliations")
def list_my_affiliated_volunteers(db: Session = Depends(get_db), current_user=Depends(require_roles("ORGANIZATION"))):
    organization = organization_for_user(db, current_user.id)
    if not organization:
        raise HTTPException(status_code=404, detail="Organization application not found")
    rows = db.query(VolunteerAffiliation, Volunteer).join(Volunteer, Volunteer.id == VolunteerAffiliation.volunteer_id).filter(
        VolunteerAffiliation.organization_id == organization.id).order_by(VolunteerAffiliation.effective_from.desc()).all()
    return [{"affiliation_id": link.id, "status": link.status, "volunteer_reference": volunteer.public_reference_id,
        "skills": volunteer.skills, "availability_status": volunteer.availability_status,
        "verification_status": volunteer.verification_status, "operational_readiness_status": volunteer.operational_readiness_status}
        for link, volunteer in rows]


@router.post("/me/offers", status_code=201)
def create_support_offer(payload: SupportOfferCreate, db: Session = Depends(get_db), current_user=Depends(require_roles("ORGANIZATION"))):
    organization = organization_for_user(db, current_user.id, verified=False)
    if not organization:
        raise HTTPException(status_code=404, detail="Organization application not found")
    blockers = organization_operational_eligibility_blockers(db, organization)
    if blockers:
        raise HTTPException(status_code=409, detail={
            "code": "ORGANIZATION_OPERATIONAL_ELIGIBILITY_INCOMPLETE", "missing": blockers,
        })
    # Serialize offers per organization so the duplicate-capacity check is safe
    # under concurrency. Volunteer offers have NULL target columns, which a
    # normal unique constraint cannot use to prevent duplicates.
    organization = db.query(Organization).filter_by(id=organization.id).with_for_update().one()
    disaster = db.get(DisasterEvent, payload.disaster_id)
    if not disaster or not allows_support_offers(disaster):
        raise HTTPException(status_code=409, detail="Disaster is not accepting new support offers")
    offer_type, resource_id, unit, target_quantity = None, None, "unit", payload.quantity
    inventory = vehicle = shelter = None
    if payload.inventory_id is not None:
        offer_type = "INVENTORY"
        inventory = db.query(Inventory).filter_by(id=payload.inventory_id, organization_id=organization.id).with_for_update().first()
        if not inventory:
            raise HTTPException(status_code=404, detail="Organization inventory item not found")
        resource = db.get(Resource, inventory.resource_id)
        resource_id, unit = resource.id, resource.unit
    elif payload.vehicle_id is not None:
        offer_type = "VEHICLE"
        vehicle = db.query(Vehicle).filter_by(id=payload.vehicle_id, organization_id=organization.id).with_for_update().first()
        if not vehicle or vehicle.verification_status != "VERIFIED" or vehicle.operational_status != "OPERATIONAL" or vehicle.availability_status != "AVAILABLE":
            raise HTTPException(status_code=409, detail="Only available verified operational organization vehicles can be offered")
        unit, target_quantity = "vehicle", 1
    elif payload.shelter_id is not None:
        offer_type = "SHELTER"
        shelter = db.query(Shelter).filter_by(id=payload.shelter_id, organization_id=organization.id).with_for_update().first()
        if not shelter or shelter.status != "ACTIVE" or shelter.operational_status != "OPERATIONAL" or not shelter.operationally_suitable:
            raise HTTPException(status_code=409, detail="Only operationally suitable active organization shelters can be offered")
        unit, target_quantity = "person_capacity", payload.quantity
        if target_quantity > shelter.total_capacity - shelter.current_occupancy - shelter.reserved_occupancy:
            raise HTTPException(status_code=409, detail="Shelter offer exceeds available capacity")
    else:
        offer_type = "VOLUNTEERS"
        target_quantity, unit = payload.volunteer_capacity, "volunteers"
        verified_count = db.query(VolunteerAffiliation.id).join(Volunteer, Volunteer.id == VolunteerAffiliation.volunteer_id).filter(
            VolunteerAffiliation.organization_id == organization.id, VolunteerAffiliation.status == "APPROVED",
            Volunteer.verification_status == "VERIFIED", Volunteer.identity_verification_status == "VERIFIED",
            Volunteer.operational_readiness_status == "READY", Volunteer.availability_status == "AVAILABLE").count()
        if target_quantity > verified_count:
            raise HTTPException(status_code=409, detail="Offer exceeds verified available affiliated volunteer capacity")
    previous = db.query(DisasterSupportOffer).filter_by(organization_id=organization.id, idempotency_key=payload.idempotency_key).first()
    if previous:
        if (previous.disaster_id, previous.offer_type, previous.inventory_id, previous.vehicle_id, previous.shelter_id, previous.quantity) == (disaster.id, offer_type, inventory.id if inventory else None, vehicle.id if vehicle else None, shelter.id if shelter else None, target_quantity):
            return previous
        raise HTTPException(status_code=409, detail="Idempotency key was used for a different support offer")
    if offer_type == "VOLUNTEERS":
        active_volunteer_offer = db.query(DisasterSupportOffer.id).filter(
            DisasterSupportOffer.organization_id == organization.id,
            DisasterSupportOffer.disaster_id == disaster.id,
            DisasterSupportOffer.offer_type == "VOLUNTEERS",
            DisasterSupportOffer.status.in_(["OFFERED", "ACTIVE"]),
        ).first()
        if active_volunteer_offer:
            raise HTTPException(status_code=409, detail="An active volunteer-capacity offer already exists for this disaster")
    if inventory:
        commitments = db.query(DisasterSupportOffer).filter(DisasterSupportOffer.inventory_id == inventory.id,
            DisasterSupportOffer.status.in_(["OFFERED", "ACTIVE"])).with_for_update().all()
        if target_quantity + sum(row.quantity for row in commitments) > inventory.available_quantity:
            raise HTTPException(status_code=409, detail="Offer exceeds uncommitted available inventory")
    row = DisasterSupportOffer(organization_id=organization.id, disaster_id=disaster.id,
        resource_id=resource_id, inventory_id=inventory.id if inventory else None,
        offer_type=offer_type, vehicle_id=vehicle.id if vehicle else None, shelter_id=shelter.id if shelter else None,
        volunteer_capacity=target_quantity if offer_type == "VOLUNTEERS" else 0,
        quantity=target_quantity, unit=unit,
        operational_area=payload.operational_area, available_from=payload.available_from,
        available_until=payload.available_until, idempotency_key=payload.idempotency_key, status="OFFERED")
    db.add(row)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Support offer conflicts with an existing offer")
    db.refresh(row)
    return row


@router.get("/me/offers")
def list_my_support_offers(db: Session = Depends(get_db), current_user=Depends(require_roles("ORGANIZATION"))):
    organization = organization_for_user(db, current_user.id)
    if not organization:
        raise HTTPException(status_code=404, detail="Organization application not found")
    return db.query(DisasterSupportOffer).filter_by(organization_id=organization.id).order_by(DisasterSupportOffer.created_at.desc()).all()


@router.patch("/me/offers/{offer_id}")
def update_my_support_offer(offer_id: int, quantity: int | None = None, withdraw: bool = False, db: Session = Depends(get_db), current_user=Depends(require_roles("ORGANIZATION"))):
    organization = organization_for_user(db, current_user.id, verified=False)
    if not organization:
        raise HTTPException(status_code=404, detail="Organization application not found")
    blockers = organization_operational_eligibility_blockers(db, organization)
    if blockers:
        raise HTTPException(status_code=409, detail={
            "code": "ORGANIZATION_OPERATIONAL_ELIGIBILITY_INCOMPLETE", "missing": blockers,
        })
    row = db.query(DisasterSupportOffer).filter_by(id=offer_id, organization_id=organization.id if organization else -1).with_for_update().first()
    if not row:
        raise HTTPException(status_code=404, detail="Support offer not found")
    if withdraw:
        if row.status not in {"OFFERED", "ACTIVE"}:
            raise HTTPException(status_code=409, detail="Committed offer cannot be withdrawn")
        row.status = "WITHDRAWN"
    elif quantity is not None:
        if quantity <= 0:
            raise HTTPException(status_code=422, detail="Quantity must be positive")
        if row.offer_type == "INVENTORY":
            reserved = db.query(DisasterSupportOffer).filter(DisasterSupportOffer.inventory_id == row.inventory_id,
                DisasterSupportOffer.id != row.id, DisasterSupportOffer.status.in_(["OFFERED", "ACTIVE"])).with_for_update().all()
            inventory = db.query(Inventory).filter_by(id=row.inventory_id, organization_id=organization.id).with_for_update().first()
            if not inventory or quantity + sum(item.quantity for item in reserved) > inventory.available_quantity:
                raise HTTPException(status_code=409, detail="Updated offers exceed available inventory")
        elif row.offer_type == "VEHICLE" and quantity != 1:
            raise HTTPException(status_code=422, detail="Vehicle offers have quantity one")
        elif row.offer_type == "SHELTER":
            shelter = db.query(Shelter).filter_by(id=row.shelter_id, organization_id=organization.id).with_for_update().first()
            if not shelter or quantity > shelter.total_capacity - shelter.current_occupancy - shelter.reserved_occupancy:
                raise HTTPException(status_code=409, detail="Updated offer exceeds available shelter capacity")
        elif row.offer_type == "VOLUNTEERS":
            verified_count = db.query(VolunteerAffiliation.id).join(Volunteer, Volunteer.id == VolunteerAffiliation.volunteer_id).filter(
                VolunteerAffiliation.organization_id == organization.id, VolunteerAffiliation.status == "APPROVED",
                Volunteer.verification_status == "VERIFIED", Volunteer.identity_verification_status == "VERIFIED",
                Volunteer.operational_readiness_status == "READY", Volunteer.availability_status == "AVAILABLE").count()
            if quantity > verified_count:
                raise HTTPException(status_code=409, detail="Updated offer exceeds verified available volunteer capacity")
            row.volunteer_capacity = quantity
        row.quantity = quantity
    else:
        raise HTTPException(status_code=422, detail="Provide quantity or set withdraw=true")
    db.commit()
    db.refresh(row)
    return row


# 3. GET ORGANIZATION BY ID
@router.get(
    "/{organization_id}",
    response_model=OrganizationResponse
)
def get_organization(
    organization_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_roles("ADMIN", "RELIEF_COORDINATOR", "ORGANIZATION"))
):

    organization = db.query(Organization).filter(
        Organization.id == organization_id
    ).with_for_update().first()

    if not organization:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Organization not found"
        )

    if current_user.role.upper() == "ORGANIZATION":
        applicant = db.get(OrganizationApplicant, current_user.id)
        if applicant is None or applicant.organization_id != organization.id:
            raise HTTPException(status_code=404, detail="Organization not found")

    return organization


# 4. UPDATE ORGANIZATION
@router.put(
    "/{organization_id}",
    response_model=OrganizationResponse
)
def update_organization(
    organization_id: int,
    payload: OrganizationUpdate,
    db: Session = Depends(get_db),
    current_user=Depends(require_roles("ADMIN"))
):

    organization = db.query(Organization).filter(
        Organization.id == organization_id
    ).first()

    if not organization:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Organization not found"
        )

    update_data = payload.model_dump(
        exclude_unset=True,
        exclude_none=True
    )

    relevant_review_fields = {"name", "registration_number", "registration_authority", "operational_areas"}
    review_details_changed = any(field in relevant_review_fields and getattr(organization, field) != value for field, value in update_data.items())
    contact_phone_changed = "contact_phone" in update_data and organization.contact_phone != update_data["contact_phone"]
    previous_status = organization.verification_status

    for field, value in update_data.items():
        setattr(organization, field, value)
    if review_details_changed:
        organization.registration_verification_status = "UNDER_REVIEW"
        if organization.verification_status == "VERIFIED":
            organization.verification_status = "UNDER_REVIEW"
            organization.verified_at = None
        db.add(ProfileVerificationEvent(
            profile_type="NGO", profile_id=organization.id, actor_user_id=current_user.id,
            from_status=previous_status, to_status=organization.verification_status,
            remarks="Organization registration details changed; administrator review is required.",
        ))
    if contact_phone_changed:
        organization.contact_verified_at = None
        if organization.verification_status == "VERIFIED":
            organization.verification_status = "UNDER_REVIEW"
            organization.verified_at = None
        db.add(ProfileVerificationEvent(
            profile_type="NGO", profile_id=organization.id, actor_user_id=current_user.id,
            from_status=previous_status, to_status=organization.verification_status,
            remarks="Organization contact mobile changed; mobile verification is required.",
        ))

    try:
        db.commit()
        db.refresh(organization)

    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Organization registration number already exists"
        )

    return organization


# 5. DELETE ORGANIZATION
@router.delete(
    "/{organization_id}",
    status_code=status.HTTP_200_OK
)
def delete_organization(
    organization_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_roles("ADMIN"))
):

    organization = db.query(Organization).filter(
        Organization.id == organization_id
    ).first()

    if not organization:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Organization not found"
        )

    db.delete(organization)
    db.commit()

    return {
        "message": "Organization deleted successfully"
    }


# 6. VERIFY ORGANIZATION
@router.patch(
    "/{organization_id}/verification",
    response_model=OrganizationResponse
)
def update_organization_verification(
    organization_id: int,
    payload: OrganizationVerificationUpdate,
    db: Session = Depends(get_db),
    current_user=Depends(require_roles("ADMIN"))
):

    organization = db.query(Organization).filter(
        Organization.id == organization_id
    ).first()

    if not organization:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Organization not found"
        )

    previous = organization.verification_status
    target_status = payload.verification_status or previous
    registration_target = payload.registration_verification_status or organization.registration_verification_status
    if (payload.manual_registration_evidence_reviewed or payload.manual_registration_evidence_type) and registration_target != "VERIFIED":
        raise HTTPException(status_code=422, detail="Manual registration evidence is accepted only when recording VERIFIED registration status")
    if target_status == previous and registration_target == organization.registration_verification_status:
        raise HTTPException(status_code=409, detail="Choose a new review decision before saving")
    if target_status != previous and target_status not in IDENTITY_TRANSITIONS.get(previous, set()):
        raise HTTPException(status_code=409, detail="That organization status transition is not allowed")
    if target_status != previous:
        try:
            require_review_reason(target_status, payload.remarks)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    if target_status == "VERIFIED":
        if (
            organization.identity_verification_status != "VERIFIED"
            or registration_target != "VERIFIED"
        ):
            raise HTTPException(status_code=409, detail="Representative identity, contact and registration review are required before NGO approval")
        applicant = db.query(OrganizationApplicant).filter(OrganizationApplicant.organization_id == organization.id).first()
        representative = db.get(User, applicant.user_id) if applicant else None
        latest_identity = db.query(IdentityVerification).filter(
            IdentityVerification.user_id == (representative.id if representative else -1)
        ).order_by(IdentityVerification.submitted_at.desc(), IdentityVerification.id.desc()).first()
        from app.services.phone_verification import organization_contact_phone_verification, phone_verification
        if representative is None or not phone_verification(db, representative).is_genuine:
            raise HTTPException(status_code=409, detail="An authorized representative must verify the contact mobile before NGO approval")
        if not organization_contact_phone_verification(db, organization, representative).is_genuine:
            raise HTTPException(status_code=409, detail="The organization contact phone requires genuine manual or provider verification")
        if latest_identity is None or latest_identity.status != "VERIFIED" or latest_identity.is_mock:
            raise HTTPException(status_code=409, detail="A genuine non-MOCK representative identity review is required before NGO approval")
    if registration_target == "VERIFIED" and registration_target != organization.registration_verification_status:
        if (
            not payload.manual_registration_evidence_reviewed
            or not payload.manual_registration_evidence_type
            or not organization.registration_number
            or not organization.registration_authority
        ):
            raise HTTPException(
                status_code=409,
                detail="NGO registration approval requires a reviewed official certificate or registry record and populated registration details",
            )
    registration_changed = payload.registration_verification_status is not None and payload.registration_verification_status != organization.registration_verification_status
    notification_events = []
    if registration_changed:
        previous_registration = organization.registration_verification_status
        if payload.registration_verification_status not in IDENTITY_TRANSITIONS.get(previous_registration, set()):
            raise HTTPException(status_code=409, detail="That registration status transition is not allowed")
        try:
            require_review_reason(payload.registration_verification_status, payload.remarks)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        organization.registration_verification_status = payload.registration_verification_status
        registration_event = ProfileVerificationEvent(
            profile_type="NGO", profile_id=organization.id, actor_user_id=current_user.id,
            from_status=previous_registration,
            to_status=payload.registration_verification_status,
            remarks=(f"Manual evidence type: {payload.manual_registration_evidence_type}. {payload.remarks or ''}".strip()),
        )
        db.add(registration_event)
        notification_events.append((registration_event, "registration"))
    review_event = None
    organization.verification_status = target_status
    organization.reviewed_by_id = current_user.id
    organization.verification_remarks = payload.remarks
    organization.verified_at = now_utc() if target_status == "VERIFIED" else None
    if target_status != previous:
        review_event = ProfileVerificationEvent(
            profile_type="NGO", profile_id=organization.id, actor_user_id=current_user.id,
            from_status=previous, to_status=target_status, remarks=payload.remarks,
        )
        db.add(review_event)
        notification_events.append((review_event, "profile"))
    db.add(AuditLog(user_id=current_user.id, action="NGO_REVIEW_DECIDED", entity_type="ORGANIZATION", entity_id=organization.id,
                    description=f"Organization review changed from {previous} to {target_status}." if target_status != previous else "Organization registration review updated."))
    db.flush()
    if notification_events:
        applicant = db.query(OrganizationApplicant).filter(OrganizationApplicant.organization_id == organization.id).first()
        representative = db.get(User, applicant.user_id) if applicant else None
        if representative and representative.is_active:
            for event, stage in notification_events:
                chosen_status = event.to_status
                create_notification(db, user_id=representative.id, event_key=f"ngo-review:{event.id}",
                                    notification_type="ACCOUNT_REVIEW", title="Organization review updated",
                                    message=(payload.remarks.strip() if payload.remarks else f"Your organization {stage} review is now {chosen_status.replace('_', ' ').lower()}.") )

    db.commit()
    db.refresh(organization)

    return organization
