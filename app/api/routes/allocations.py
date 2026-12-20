
from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from app.database.db import get_db
from app.models.models import (
    Allocation,
    ApprovalRequest,
    AdminMFACredential,
    Inventory,
    Vehicle,
    ReliefRequest,
    Shelter,
    Volunteer,
    User,
    Assignment, AllocationItem, ResourceReservation, InventoryMovement,
    IdentityVerification, Organization, OrganizationApplicant, VolunteerDisasterAvailability,
    Citizen,
    AgentRun,
    DisasterEvent,
)
from app.schemas.allocation import (
    AllocationCreate,
    AllocationUpdate,
    AllocationStatusUpdate,
    AllocationResponse,
    VolunteerAssignmentResponse
)
from app.core.dependencies import require_roles
from app.api.routes.audit_logs import record_audit_log
from app.services.relief_requests import append_authorized_workflow_status
from app.services.relief_operations import (
    match_resources, volunteer_operationally_eligible, organization_for_user,
    organization_operationally_eligible, organization_operational_eligibility_blockers,
)
from app.models.models import DeliveryOTPChallenge, DeliveryConfirmation, AssignmentProgress, DisasterSupportOffer
from app.schemas.relief_operations import AssignmentDecision, AssignmentProgressCreate, DeliveryOTPRequest, DeliveryConfirm, ManualDeliveryConfirm, ResourceReturnConfirm
from app.core.security import purpose_secret_digest, verify_purpose_secret_digest
from app.services.identity_providers import get_otp_provider, ProviderUnavailable
from app.services.relief_operations import support_offers_allowed
from app.services.disaster_operations import allows_new_relief_requests
from app.services.phone_verification import phone_verification
from datetime import datetime, timedelta, timezone
import secrets
import hashlib
from math import isfinite
import logging

router = APIRouter(
    prefix="/allocations",
    tags=["Allocations"]
)
logger = logging.getLogger(__name__)


def _enqueue_assignment_available_notification(db: Session, allocation: Allocation, assignment_id: int | None) -> None:
    """Persist a deduplicated responder notification after dispatch commits."""
    if assignment_id is None:
        return
    try:
        assignment = db.get(Assignment, assignment_id)
        if assignment is None:
            return
        recipient_id = None
        if assignment.volunteer_id is not None:
            volunteer = db.get(Volunteer, assignment.volunteer_id)
            recipient_id = volunteer.user_id if volunteer else None
        elif assignment.organization_id is not None:
            applicant = db.query(OrganizationApplicant).filter_by(
                organization_id=assignment.organization_id,
            ).first()
            recipient_id = applicant.user_id if applicant else None
        if recipient_id is None:
            return
        from app.ai.agents.notification_agent import analyze_notification_request
        from app.services.notification_service import create_notification
        draft = analyze_notification_request(
            db, request_id=allocation.request_id, user_id=recipient_id,
            notification_type="ASSIGNMENT_AVAILABLE", assignment_id=assignment.id,
        ).notification_draft
        create_notification(
            db, user_id=recipient_id,
            event_key=f"assignment-available:{assignment.id}",
            notification_type="ASSIGNMENT_AVAILABLE", title=draft.title,
            message=draft.message, request_id=allocation.request_id,
            send_email=True,
        )
        db.commit()
    except Exception:
        db.rollback()
        # Notification failure is noncritical after committed dispatch.
        logger.error("Assignment notification enqueue failed after dispatch commit")


# Helper: Validate an optional shelter assignment.
def validate_shelter(
    db: Session,
    shelter_id: int,
    required_spaces: int = 1,
):
    if type(required_spaces) is not int or required_spaces <= 0:
        raise HTTPException(
            status_code=422,
            detail="Required shelter spaces must be positive",
        )

    shelter = (
        db.query(Shelter)
        .filter(Shelter.id == shelter_id)
        .with_for_update()
        .first()
    )

    if shelter is None:
        raise HTTPException(
            status_code=404,
            detail="Shelter not found",
        )

    if shelter.status != "ACTIVE":
        raise HTTPException(
            status_code=409,
            detail="Shelter is not active",
        )
    if shelter.operational_status != "OPERATIONAL" or not shelter.operationally_suitable:
        raise HTTPException(status_code=409, detail="Shelter requires current administrator-confirmed operational suitability")

    available_spaces = (
        shelter.total_capacity - shelter.current_occupancy - shelter.reserved_occupancy
    )

    if available_spaces < required_spaces:
        raise HTTPException(
            status_code=409,
            detail=(
                "Insufficient shelter capacity for "
                "the requested group"
            ),
        )

    return shelter


# Helper: Validate an optional volunteer assignment.
def validate_volunteer(db: Session, volunteer_id: int, disaster_id: int | None = None):
    volunteer = db.query(Volunteer).filter(
        Volunteer.id == volunteer_id
    ).with_for_update().first()

    if not volunteer:
        raise HTTPException(
            status_code=404,
            detail="Volunteer not found"
        )

    if not volunteer_operationally_eligible(db, volunteer):
        raise HTTPException(
            status_code=409,
            detail="Volunteer must be currently verified, approved, available and operationally ready"
        )
    active_count = db.query(Assignment.id).filter(Assignment.volunteer_id == volunteer.id,
        Assignment.status.in_(["ASSIGNED", "ACCEPTED", "IN_PROGRESS", "PARTIALLY_COMPLETED"])).count()
    if active_count >= volunteer.max_assignment_capacity:
        raise HTTPException(status_code=409, detail="Volunteer assignment capacity is already reached")
    if disaster_id is not None and not db.query(VolunteerDisasterAvailability.id).filter(
        VolunteerDisasterAvailability.volunteer_id == volunteer.id,
        VolunteerDisasterAvailability.disaster_id == disaster_id,
        VolunteerDisasterAvailability.status == "AVAILABLE",
        (VolunteerDisasterAvailability.available_from.is_(None) | (VolunteerDisasterAvailability.available_from <= datetime.now(timezone.utc))),
        (VolunteerDisasterAvailability.available_until.is_(None) | (VolunteerDisasterAvailability.available_until > datetime.now(timezone.utc))),
    ).first():
        raise HTTPException(status_code=409, detail="Volunteer has no active availability declaration for this disaster")

    if volunteer.availability_status != "AVAILABLE":
        raise HTTPException(
            status_code=409,
            detail="Volunteer is not currently available"
        )

    user = db.get(User, volunteer.user_id)
    if user is None or not user.is_active:
        raise HTTPException(status_code=409, detail="Volunteer account is inactive")
    return volunteer

# Helper: Reserve explicitly approved inventory quantities.
# This function does not commit the transaction.
def reserve_inventory(
    db: Session,
    allocation_details: dict,
):
    reservations = allocation_details.get(
        "inventory_reservations"
    )

    # Legacy allocations without explicit inventory references
    # do not reserve stock.
    if reservations is None:
        return

    if not isinstance(reservations, list) or not reservations:
        raise HTTPException(
            status_code=422,
            detail="inventory_reservations must be a nonempty list",
        )

    validated = []
    seen_ids = set()

    for item in reservations:
        if not isinstance(item, dict) or set(item) != {
            "inventory_id",
            "quantity",
        }:
            raise HTTPException(
                status_code=422,
                detail="Invalid inventory reservation structure",
            )

        inventory_id = item["inventory_id"]
        quantity = item["quantity"]

        if (
            type(inventory_id) is not int
            or inventory_id <= 0
            or type(quantity) is not int
            or quantity <= 0
            or inventory_id in seen_ids
        ):
            raise HTTPException(
                status_code=422,
                detail="Invalid or duplicate inventory reservation",
            )

        seen_ids.add(inventory_id)
        validated.append((inventory_id, quantity))

    # Consistent lock ordering helps avoid deadlocks when
    # concurrent allocations request overlapping inventory.
    for inventory_id, quantity in sorted(validated):
        inventory = (
            db.query(Inventory)
            .filter(Inventory.id == inventory_id)
            .with_for_update()
            .first()
        )

        if inventory is None:
            raise HTTPException(
                status_code=404,
                detail=f"Inventory {inventory_id} not found",
            )

        if inventory.expires_at is not None and inventory.expires_at <= datetime.now(timezone.utc):
            raise HTTPException(status_code=409, detail="Expired inventory cannot be allocated")

        if inventory.available_quantity < quantity:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Insufficient available inventory "
                    f"for inventory ID {inventory_id}"
                ),
            )

        inventory.available_quantity -= quantity
        inventory.reserved_quantity += quantity




# Helper: Release reserved inventory when an allocation is cancelled.
# The caller owns the database transaction.
def release_inventory(db: Session, allocation_details: dict):
    reservations = allocation_details.get("inventory_reservations")

    if reservations is None:
        return

    if not isinstance(reservations, list) or not reservations:
        raise HTTPException(
            status_code=409,
            detail="Stored inventory reservations are invalid",
        )

    validated = []
    seen_ids = set()

    for item in reservations:
        if not isinstance(item, dict) or set(item) != {
            "inventory_id",
            "quantity",
        }:
            raise HTTPException(
                status_code=409,
                detail="Invalid stored inventory reservation",
            )

        inventory_id = item["inventory_id"]
        quantity = item["quantity"]

        if (
            type(inventory_id) is not int
            or inventory_id <= 0
            or type(quantity) is not int
            or quantity <= 0
            or inventory_id in seen_ids
        ):
            raise HTTPException(
                status_code=409,
                detail="Invalid or duplicate stored reservation",
            )

        seen_ids.add(inventory_id)
        validated.append((inventory_id, quantity))

    for inventory_id, quantity in sorted(validated):
        inventory = (
            db.query(Inventory)
            .filter(Inventory.id == inventory_id)
            .with_for_update()
            .first()
        )

        if inventory is None:
            raise HTTPException(
                status_code=409,
                detail=f"Reserved inventory {inventory_id} is missing",
            )

        if inventory.reserved_quantity < quantity:
            raise HTTPException(
                status_code=409,
                detail=f"Insufficient reserved stock for inventory {inventory_id}",
            )

        inventory.reserved_quantity -= quantity
        inventory.available_quantity += quantity


# 1. Create an allocation
@router.post(
    "/",
    response_model=AllocationResponse,
    status_code=status.HTTP_201_CREATED
)
def create_allocation(
    payload: AllocationCreate,
    response: Response,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    )
):
    existing_for_request = db.query(Allocation.id).filter_by(request_id=payload.request_id).first()
    allocation = create_approved_allocation_transaction(payload, db, current_user)
    if existing_for_request is not None:
        response.status_code = status.HTTP_200_OK
    return allocation


def create_approved_allocation_transaction(
    payload: AllocationCreate,
    db: Session,
    current_user: User,
    *,
    commit: bool = True,
):
    # Serialize allocations for the same relief request.
    # PostgreSQL row locks are held until commit/rollback.
    relief_request = (
        db.query(ReliefRequest)
        .filter(ReliefRequest.id == payload.request_id)
        .with_for_update()
        .first()
    )

    if relief_request is None:
        raise HTTPException(
            status_code=404,
            detail="Relief request not found"
        )

    # Require an actual, recorded human approval.
    latest_approval = (
        db.query(ApprovalRequest)
        .filter(
            ApprovalRequest.request_id == payload.request_id,
            ApprovalRequest.approval_type == "ALLOCATION",
        )
        .order_by(ApprovalRequest.id.desc())
        .with_for_update()
        .first()
    )

    if (latest_approval is None or latest_approval.decision != "APPROVED"
            or latest_approval.approved_by is None or latest_approval.decided_at is None):
        raise HTTPException(
            status_code=409,
            detail="The latest allocation proposal has no valid human approval"
        )

    expected_plan = {
        "shelter_id": payload.shelter_id,
        "volunteer_id": payload.volunteer_id,
        "allocation_details": payload.allocation_details,
    }
    if payload.organization_id is not None:
        if payload.volunteer_id is not None:
            raise HTTPException(status_code=422, detail="An allocation can target one responder at a time")
        expected_plan["organization_id"] = payload.organization_id

    # Compare JSON without depending on dictionary key order.
    # Reject plans with missing or additional fields.
    from json import dumps

    expected_json = dumps(expected_plan, sort_keys=True)

    recorded_plan = latest_approval.proposed_plan if isinstance(latest_approval.proposed_plan, dict) else {}
    executable_plan = {key: recorded_plan.get(key) for key in expected_plan}
    metadata_valid = (recorded_plan.get("proposal_version") == latest_approval.id
        and recorded_plan.get("proposal_reference") == latest_approval.workflow_id
        and isinstance(recorded_plan.get("review_snapshot"), dict))
    matching_approval = latest_approval if metadata_valid and executable_plan == expected_plan and dumps(executable_plan, sort_keys=True) == expected_json else None

    if matching_approval is None:
        raise HTTPException(
            status_code=409,
            detail="Allocation does not match a human-approved plan"
        )
    approver = db.get(User, matching_approval.approved_by)
    if approver is None or not approver.is_active or approver.role.upper() != "ADMIN":
        raise HTTPException(status_code=409, detail="Recorded approver is no longer authorized")
    if not db.query(AdminMFACredential.user_id).filter(
        AdminMFACredential.user_id == approver.id,
        AdminMFACredential.confirmed_at.is_not(None),
    ).first():
        raise HTTPException(status_code=409, detail="Recorded approver has no confirmed MFA")

    # Legacy HITL workflow deadlines live with the persisted Supervisor run.
    agent_run = db.query(AgentRun).filter_by(workflow_id=matching_approval.workflow_id,
        request_id=matching_approval.request_id, agent_name="SUPERVISOR", execution_status="COMPLETED").first()
    metadata = agent_run.input_data if agent_run and isinstance(agent_run.input_data, dict) else {}
    expires_at = metadata.get("expires_at")
    if expires_at:
        try:
            deadline = datetime.fromisoformat(expires_at)
            if deadline.tzinfo is None or deadline <= datetime.now(timezone.utc):
                raise ValueError
        except (TypeError, ValueError):
            raise HTTPException(status_code=409, detail="Human approval has expired or has an invalid deadline")

    existing = db.query(Allocation).filter_by(approval_request_id=latest_approval.id).with_for_update().first()
    if existing is not None:
        return existing
    if relief_request.status != "APPROVED":
        raise HTTPException(status_code=409, detail="Relief request is not awaiting allocation")
    operation_disaster = db.get(DisasterEvent, relief_request.disaster_id)
    if not operation_disaster or not allows_new_relief_requests(operation_disaster):
        raise HTTPException(status_code=409, detail="Disaster is not accepting new normal allocations")
    if db.query(Allocation.id).filter(Allocation.request_id == payload.request_id).first() is not None:
        raise HTTPException(status_code=409, detail="An allocation already exists for this request")

    reserved_shelter = None

    if payload.shelter_id is not None:
        reserved_shelter = validate_shelter(
            db,
            payload.shelter_id,
            required_spaces=relief_request.people_count,
        )

    assigned_volunteer = None
    if payload.volunteer_id is not None:
        assigned_volunteer = validate_volunteer(db, payload.volunteer_id, relief_request.disaster_id)

    assigned_organization = None
    if payload.organization_id is not None:
        assigned_organization = db.query(Organization).filter_by(id=payload.organization_id).with_for_update().first()
        if not organization_operationally_eligible(db, assigned_organization):
            raise HTTPException(status_code=409, detail="Verified NGO operational eligibility is required")
        request_disaster = db.get(DisasterEvent, relief_request.disaster_id)
        if not request_disaster or not support_offers_allowed(request_disaster):
            raise HTTPException(status_code=409, detail="Disaster is not accepting new NGO assignments")
        active_offer = db.query(DisasterSupportOffer.id).filter(DisasterSupportOffer.organization_id == assigned_organization.id,
            DisasterSupportOffer.disaster_id == relief_request.disaster_id, DisasterSupportOffer.status.in_(["OFFERED", "ACTIVE"])).first()
        if not active_offer:
            raise HTTPException(status_code=409, detail="NGO has no active disaster-specific support offer")

    if not isinstance(payload.allocation_details, dict):
        raise HTTPException(
            status_code=422,
            detail="allocation_details must be a JSON object",
        )

    has_inventory = bool(payload.allocation_details.get("inventory_reservations"))
    if not any((payload.shelter_id is not None, payload.volunteer_id is not None,
                payload.organization_id is not None, has_inventory,
                payload.allocation_details.get("vehicle_id") is not None)):
        raise HTTPException(status_code=422, detail="Approved allocation contains no actionable resource or responder")

    for key, value in payload.allocation_details.items():
        if key == "vehicle_id":
            if type(value) is not int or value <= 0:
                raise HTTPException(status_code=422, detail="vehicle_id must be a positive integer")
        elif key == "cargo_weight_kg":
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value) or value < 0:
                raise HTTPException(status_code=422, detail="cargo_weight_kg must be a finite nonnegative number")
        elif key != "inventory_reservations" and not isinstance(value, str):
            raise HTTPException(
                status_code=422,
                detail=(
                    "Resource quantities require explicit "
                    "inventory_reservations"
                ),
            )

    vehicle = None
    vehicle_id = payload.allocation_details.get("vehicle_id")
    if vehicle_id is not None:
        vehicle = db.query(Vehicle).filter(Vehicle.id == vehicle_id).with_for_update().first()
        if vehicle is None:
            raise HTTPException(status_code=404, detail="Vehicle not found")
        if vehicle.availability_status != "AVAILABLE":
            raise HTTPException(status_code=409, detail="Vehicle is not available")
        if vehicle.seating_capacity < relief_request.people_count:
            raise HTTPException(status_code=409, detail="Vehicle seating capacity is below the affected population")
        if assigned_organization is not None and vehicle.organization_id != assigned_organization.id:
            raise HTTPException(status_code=409, detail="NGO allocation vehicle must be owned by that organization")
        if assigned_volunteer is not None and vehicle.volunteer_id != assigned_volunteer.id and vehicle.organization_id != assigned_volunteer.organization_id:
            raise HTTPException(status_code=409, detail="Vehicle must be owned by the assigned volunteer or their affiliated NGO")
        if vehicle.verification_status != "VERIFIED" or vehicle.operational_status != "OPERATIONAL" or (vehicle.is_ambulance and not vehicle.ambulance_verified):
            raise HTTPException(status_code=409, detail="Vehicle is not verified for operational assignment")
        inventory_reservations = payload.allocation_details.get("inventory_reservations", [])
        cargo_weight = payload.allocation_details.get("cargo_weight_kg")
        if inventory_reservations and (vehicle.cargo_capacity_kg is None or cargo_weight is None or cargo_weight <= 0):
            raise HTTPException(status_code=409, detail="Inventory transport requires a declared cargo weight and verified vehicle capacity")
        if cargo_weight is not None and (vehicle.cargo_capacity_kg is None or cargo_weight > vehicle.cargo_capacity_kg):
            raise HTTPException(status_code=409, detail="Approved cargo weight exceeds vehicle capacity")
        already_assigned = db.query(Allocation.id).filter(Allocation.status.in_(["APPROVED", "DISPATCHED", "IN_PROGRESS"]),
            Allocation.allocation_details["vehicle_id"].as_string() == str(vehicle.id)).first()
        if already_assigned:
            raise HTTPException(status_code=409, detail="Vehicle is already committed to another allocation")
        if vehicle.volunteer_id:
            vehicle_owner = db.query(Volunteer).filter_by(id=vehicle.volunteer_id).with_for_update().first()
            if not vehicle_owner or not volunteer_operationally_eligible(db, vehicle_owner):
                raise HTTPException(status_code=409, detail="Vehicle owner is not operationally eligible")
            now = datetime.now(timezone.utc)
            if not db.query(VolunteerDisasterAvailability.id).filter(
                    VolunteerDisasterAvailability.volunteer_id == vehicle_owner.id,
                    VolunteerDisasterAvailability.disaster_id == relief_request.disaster_id,
                    VolunteerDisasterAvailability.status == "AVAILABLE",
                    (VolunteerDisasterAvailability.available_from.is_(None) | (VolunteerDisasterAvailability.available_from <= now)),
                    (VolunteerDisasterAvailability.available_until.is_(None) | (VolunteerDisasterAvailability.available_until > now)),
            ).first():
                raise HTTPException(status_code=409, detail="Vehicle owner has not declared availability for this disaster")
        vehicle_offer = db.query(DisasterSupportOffer).filter(
            DisasterSupportOffer.organization_id == vehicle.organization_id,
            DisasterSupportOffer.disaster_id == relief_request.disaster_id,
            DisasterSupportOffer.vehicle_id == vehicle.id,
            DisasterSupportOffer.offer_type == "VEHICLE",
            DisasterSupportOffer.status.in_(["OFFERED", "ACTIVE"]),
        ).first() if vehicle.organization_id else None
        now = datetime.now(timezone.utc)
        if vehicle.organization_id and (not vehicle_offer or (vehicle_offer.available_from and vehicle_offer.available_from > now) or (vehicle_offer.available_until and vehicle_offer.available_until <= now)):
            raise HTTPException(status_code=409, detail="Vehicle is not covered by an active disaster support offer")
    if assigned_organization is not None and payload.shelter_id is not None:
        shelter_offer = db.query(DisasterSupportOffer).filter(
            DisasterSupportOffer.organization_id == assigned_organization.id,
            DisasterSupportOffer.disaster_id == relief_request.disaster_id,
            DisasterSupportOffer.shelter_id == payload.shelter_id,
            DisasterSupportOffer.offer_type == "SHELTER",
            DisasterSupportOffer.status.in_(["OFFERED", "ACTIVE"]),
        ).first()
        now = datetime.now(timezone.utc)
        if not shelter_offer or (shelter_offer.available_from and shelter_offer.available_from > now) or (shelter_offer.available_until and shelter_offer.available_until <= now):
            raise HTTPException(status_code=409, detail="Shelter is not covered by an active disaster support offer")

    reserve_inventory(
        db=db,
        allocation_details=payload.allocation_details,
    )

    if payload.allocation_details.get("inventory_reservations"):
        from app.services.relief_operations import area_matches
        now = datetime.now(timezone.utc)
        for item in payload.allocation_details.get("inventory_reservations", []):
            inventory = db.query(Inventory).filter_by(id=item["inventory_id"]).with_for_update().first()
            if not inventory:
                raise HTTPException(status_code=409, detail="Approved inventory no longer exists")
            owner = db.query(Organization).filter_by(id=inventory.organization_id).with_for_update().first()
            if not organization_operationally_eligible(db, owner):
                raise HTTPException(status_code=409, detail="Inventory owner is no longer operationally eligible")
            if assigned_organization is not None and inventory.organization_id != assigned_organization.id:
                raise HTTPException(status_code=409, detail="NGO allocation inventory must belong to the assigned organization")
            offer = db.query(DisasterSupportOffer).filter(
                DisasterSupportOffer.organization_id == inventory.organization_id,
                DisasterSupportOffer.disaster_id == relief_request.disaster_id,
                DisasterSupportOffer.inventory_id == inventory.id,
                DisasterSupportOffer.offer_type == "INVENTORY",
                DisasterSupportOffer.status.in_(["OFFERED", "ACTIVE"]),
                DisasterSupportOffer.quantity >= item["quantity"],
            ).with_for_update().first()
            if (not offer or (offer.available_from and offer.available_from > now)
                    or (offer.available_until and offer.available_until <= now)
                    or not support_offers_allowed(operation_disaster)
                    or not area_matches([offer.operational_area], relief_request)):
                raise HTTPException(status_code=409, detail="Approved NGO resource is no longer covered by an active offer")
            offer.quantity -= item["quantity"]
            if offer.quantity == 0:
                offer.status = "EXHAUSTED"

    # Reserve the full group's shelter capacity in the
    # same transaction as allocation creation.
    if reserved_shelter is not None:
        reserved_shelter.reserved_occupancy += (
            relief_request.people_count
        )

    allocation = Allocation(
        request_id=payload.request_id,
        approval_request_id=matching_approval.id,
        shelter_id=payload.shelter_id,
        volunteer_id=payload.volunteer_id,
        organization_id=payload.organization_id,
        approved_by=matching_approval.approved_by,
        allocation_details=payload.allocation_details,
    )

    db.add(allocation)
    previous_request_status = relief_request.status
    relief_request.status = "ALLOCATED"
    append_authorized_workflow_status(
        db, relief_request, previous_status=previous_request_status,
        new_status="ALLOCATED", actor_id=current_user.id,
        operation="approved allocation execution",
    )

    # Obtain the allocation ID before writing the audit event.
    # This remains inside the current database transaction.
    db.flush()

    # Materialize the approved inventory commitment for quantity-level operations.
    for item in payload.allocation_details.get("inventory_reservations", []):
        inventory = db.query(Inventory).filter_by(id=item["inventory_id"]).with_for_update().one()
        allocation_item = AllocationItem(allocation_id=allocation.id, resource_id=inventory.resource_id,
            inventory_id=inventory.id, quantity=item["quantity"])
        db.add(allocation_item)
        db.flush()
        reservation = ResourceReservation(inventory_id=inventory.id, request_id=relief_request.id,
            allocation_id=allocation.id, allocation_item_id=allocation_item.id, quantity=item["quantity"], status="RESERVED")
        db.add(reservation)
        db.flush()
        db.add(InventoryMovement(inventory_id=inventory.id, organization_id=inventory.organization_id,
            actor_user_id=current_user.id, movement_type="RESERVED", quantity=item["quantity"],
            reason="Human-approved allocation reservation", idempotency_key=f"allocation:{allocation.id}:inventory:{inventory.id}",
            allocation_id=allocation.id, reservation_id=reservation.id))

    if assigned_volunteer is not None or assigned_organization is not None:
        assignment = Assignment(allocation_id=allocation.id, volunteer_id=assigned_volunteer.id if assigned_volunteer else None,
            organization_id=assigned_organization.id if assigned_organization else None,
            status="ASSIGNED", operational_instructions=payload.allocation_details.get("instructions"))
        db.add(assignment)

    record_audit_log(
        db=db,
        user_id=current_user.id,
        action="ALLOCATION_CREATED",
        entity_type="Allocation",
        entity_id=allocation.id,
        description=(
            f"Allocation {allocation.id} created for "
            f"relief request {allocation.request_id}; "
            f"approved by user {allocation.approved_by}"
        ),
    )

    if commit:
        try:
            db.commit()
        except Exception:
            db.rollback()
            raise
        db.refresh(allocation)

    return allocation


@router.post("/{allocation_id}/dispatch")
def dispatch_approved_allocation(allocation_id: int, db: Session = Depends(get_db), current_user: User = Depends(require_roles("ADMIN"))):
    allocation = db.query(Allocation).filter_by(id=allocation_id).with_for_update().first()
    if not allocation:
        raise HTTPException(status_code=404, detail="Allocation not found")
    if allocation.status == "DISPATCHED":
        assignment_id = db.query(Assignment.id).filter_by(allocation_id=allocation.id).scalar()
        _enqueue_assignment_available_notification(db, allocation, assignment_id)
        return {"allocation_reference": allocation.public_reference_id, "status": "DISPATCHED"}
    if allocation.status != "APPROVED":
        raise HTTPException(status_code=409, detail="Allocation is not awaiting dispatch")
    latest_approval_id = db.query(ApprovalRequest.id).filter_by(request_id=allocation.request_id, approval_type="ALLOCATION").order_by(ApprovalRequest.id.desc()).limit(1).scalar()
    approval = db.query(ApprovalRequest).filter_by(id=allocation.approval_request_id, request_id=allocation.request_id, approval_type="ALLOCATION", decision="APPROVED").with_for_update().first()
    if not approval or approval.id != latest_approval_id or not approval.approved_by or not approval.decided_at:
        raise HTTPException(status_code=409, detail="Current human approval is missing or no longer valid")
    approver = db.get(User, approval.approved_by)
    if approver is None or not approver.is_active or approver.role.upper() not in {"ADMIN", "RELIEF_COORDINATOR"}:
        raise HTTPException(status_code=409, detail="Recorded approver is no longer authorized")
    expected_plan = {"shelter_id": allocation.shelter_id, "volunteer_id": allocation.volunteer_id,
        "allocation_details": allocation.allocation_details}
    if allocation.organization_id is not None:
        expected_plan["organization_id"] = allocation.organization_id
    from json import dumps
    recorded_plan = approval.proposed_plan if isinstance(approval.proposed_plan, dict) else {}
    executable_plan = {key: recorded_plan.get(key) for key in expected_plan}
    if (recorded_plan.get("proposal_version") != approval.id
            or recorded_plan.get("proposal_reference") != approval.workflow_id
            or not isinstance(recorded_plan.get("review_snapshot"), dict)
            or dumps(executable_plan, sort_keys=True) != dumps(expected_plan, sort_keys=True)):
        raise HTTPException(status_code=409, detail="Allocation no longer matches the authorized proposal")
    approval_run = db.query(AgentRun).filter_by(workflow_id=approval.workflow_id, request_id=approval.request_id,
        agent_name="SUPERVISOR", execution_status="COMPLETED").first()
    approval_meta = approval_run.input_data if approval_run and isinstance(approval_run.input_data, dict) else {}
    if approval_meta.get("expires_at"):
        try:
            approval_deadline = datetime.fromisoformat(approval_meta["expires_at"])
            if approval_deadline.tzinfo is None or approval_deadline <= datetime.now(timezone.utc):
                raise ValueError
        except (TypeError, ValueError):
            raise HTTPException(status_code=409, detail="Human approval has expired or has an invalid deadline")
    details = allocation.allocation_details if isinstance(allocation.allocation_details, dict) else {}
    if allocation.volunteer_id is not None:
        assigned_volunteer = db.query(Volunteer).filter_by(id=allocation.volunteer_id).with_for_update().first()
        if not assigned_volunteer or not volunteer_operationally_eligible(db, assigned_volunteer):
            raise HTTPException(status_code=409, detail="Assigned volunteer is no longer operationally eligible")
        request = db.get(ReliefRequest, allocation.request_id)
        if request is None or not db.query(VolunteerDisasterAvailability.id).filter(
                VolunteerDisasterAvailability.volunteer_id == assigned_volunteer.id,
                VolunteerDisasterAvailability.disaster_id == request.disaster_id,
                VolunteerDisasterAvailability.status == "AVAILABLE",
                (VolunteerDisasterAvailability.available_from.is_(None) | (VolunteerDisasterAvailability.available_from <= datetime.now(timezone.utc))),
                (VolunteerDisasterAvailability.available_until.is_(None) | (VolunteerDisasterAvailability.available_until > datetime.now(timezone.utc))),
        ).first():
            raise HTTPException(status_code=409, detail="Volunteer disaster-specific availability is no longer valid")
    for reserve_item in details.get("inventory_reservations", []):
        inventory = db.query(Inventory).filter_by(id=reserve_item["inventory_id"]).with_for_update().first()
        item = db.query(AllocationItem).filter_by(allocation_id=allocation.id, inventory_id=reserve_item["inventory_id"]).with_for_update().first()
        reservation = db.query(ResourceReservation).filter_by(allocation_id=allocation.id, inventory_id=reserve_item["inventory_id"]).with_for_update().first()
        if not inventory or not item or not reservation or reservation.status != "RESERVED":
            raise HTTPException(status_code=409, detail="Approved inventory reservation is no longer available")
        quantity = reservation.quantity
        if inventory.reserved_quantity < quantity:
            raise HTTPException(status_code=409, detail="Reserved inventory is inconsistent")
        inventory.reserved_quantity -= quantity
        inventory.dispatched_quantity += quantity
        item.dispatched_quantity = quantity
        reservation.dispatched_quantity = quantity
        reservation.status = "DISPATCHED"
        db.add(InventoryMovement(inventory_id=inventory.id, organization_id=inventory.organization_id, actor_user_id=current_user.id,
            movement_type="DISPATCHED", quantity=quantity, reason="Administrator dispatched approved allocation",
            idempotency_key=f"dispatch:{allocation.id}:{inventory.id}", allocation_id=allocation.id, reservation_id=reservation.id))
    if allocation.shelter_id:
        shelter = db.query(Shelter).filter_by(id=allocation.shelter_id).with_for_update().first()
        request = db.get(ReliefRequest, allocation.request_id)
        if (not shelter or request is None or shelter.status != "ACTIVE"
                or shelter.operational_status != "OPERATIONAL" or not shelter.operationally_suitable
                or shelter.reserved_occupancy < request.people_count):
            raise HTTPException(status_code=409, detail="Shelter reservation is inconsistent")
        shelter.reserved_occupancy -= request.people_count
        shelter.current_occupancy += request.people_count
    if vehicle_id := details.get("vehicle_id"):
        vehicle = db.query(Vehicle).filter_by(id=vehicle_id).with_for_update().first()
        request = db.get(ReliefRequest, allocation.request_id)
        if (not vehicle or vehicle.availability_status != "AVAILABLE" or vehicle.operational_status != "OPERATIONAL"
                or vehicle.verification_status != "VERIFIED" or request is None
                or vehicle.seating_capacity < request.people_count):
            raise HTTPException(status_code=409, detail="Approved vehicle is no longer operationally available")
        if vehicle.is_ambulance and not vehicle.ambulance_verified:
            raise HTTPException(status_code=409, detail="Ambulance assignment requires administrator verification")
        inventory_reservations = details.get("inventory_reservations", [])
        cargo_weight = details.get("cargo_weight_kg")
        if inventory_reservations and (vehicle.cargo_capacity_kg is None or cargo_weight is None or cargo_weight <= 0):
            raise HTTPException(status_code=409, detail="Approved cargo capacity data is missing")
        if cargo_weight is not None and (vehicle.cargo_capacity_kg is None or cargo_weight > vehicle.cargo_capacity_kg):
            raise HTTPException(status_code=409, detail="Approved cargo weight exceeds current vehicle capacity")
        if vehicle.volunteer_id:
            owner = db.query(Volunteer).filter_by(id=vehicle.volunteer_id).with_for_update().first()
            request_disaster = db.get(DisasterEvent, request.disaster_id)
            if not owner or not volunteer_operationally_eligible(db, owner) or not request_disaster:
                raise HTTPException(status_code=409, detail="Vehicle owner is no longer operationally eligible")
            now = datetime.now(timezone.utc)
            if not db.query(VolunteerDisasterAvailability.id).filter(
                    VolunteerDisasterAvailability.volunteer_id == owner.id,
                    VolunteerDisasterAvailability.disaster_id == request_disaster.id,
                    VolunteerDisasterAvailability.status == "AVAILABLE",
                    (VolunteerDisasterAvailability.available_from.is_(None) | (VolunteerDisasterAvailability.available_from <= now)),
                    (VolunteerDisasterAvailability.available_until.is_(None) | (VolunteerDisasterAvailability.available_until > now)),
            ).first():
                raise HTTPException(status_code=409, detail="Vehicle owner availability is no longer valid")
        if vehicle.organization_id:
            owner = db.query(Organization).filter_by(id=vehicle.organization_id).with_for_update().first()
            offer = db.query(DisasterSupportOffer).filter(
                DisasterSupportOffer.organization_id == vehicle.organization_id,
                DisasterSupportOffer.disaster_id == request.disaster_id,
                DisasterSupportOffer.vehicle_id == vehicle.id,
                DisasterSupportOffer.offer_type == "VEHICLE",
                DisasterSupportOffer.status.in_(["OFFERED", "ACTIVE"]),
            ).with_for_update().first()
            if (not organization_operationally_eligible(db, owner) or not offer
                    or (offer.available_from and offer.available_from > datetime.now(timezone.utc))
                    or (offer.available_until and offer.available_until <= datetime.now(timezone.utc))):
                raise HTTPException(status_code=409, detail="Organization vehicle offer or verification is no longer valid")
        vehicle.availability_status = "IN_USE"
    allocation.status = "DISPATCHED"
    request_status = db.query(ReliefRequest).filter_by(id=allocation.request_id).with_for_update().one()
    previous_status = request_status.status
    if previous_status != "DISPATCHED":
        request_status.status = "DISPATCHED"
        append_authorized_workflow_status(db, request_status, previous_status=previous_status,
            new_status="DISPATCHED", actor_id=current_user.id, operation="approved resource dispatch")
    assignment_id = db.query(Assignment.id).filter_by(allocation_id=allocation.id).scalar()
    if assignment_id:
        db.add(AssignmentProgress(assignment_id=assignment_id, actor_user_id=current_user.id,
            progress_type="UPDATE", note="Approved allocation dispatched", details={}))
    db.commit()
    _enqueue_assignment_available_notification(db, allocation, assignment_id)
    return {"allocation_reference": allocation.public_reference_id, "status": allocation.status}


@router.get("/recommendations/request/{request_id}")
def get_resource_recommendations(request_id: int, limit: int = 20, db: Session = Depends(get_db), current_user: User = Depends(require_roles("ADMIN", "RELIEF_COORDINATOR"))):
    relief_request = db.get(ReliefRequest, request_id)
    if not relief_request:
        raise HTTPException(status_code=404, detail="Relief request not found")
    return match_resources(db, relief_request, limit=limit)


def _assignment_for_actor(db: Session, assignment_id: int, user: User):
    assignment = db.query(Assignment).filter_by(id=assignment_id).with_for_update().first()
    if not assignment:
        raise HTTPException(status_code=404, detail="Assignment not found")
    if assignment.volunteer_id:
        volunteer = db.get(Volunteer, assignment.volunteer_id)
        if not volunteer or volunteer.user_id != user.id:
            raise HTTPException(status_code=404, detail="Assignment not found")
        return assignment, volunteer, None
    applicant = db.get(OrganizationApplicant, user.id)
    if not applicant or applicant.organization_id != assignment.organization_id:
        raise HTTPException(status_code=404, detail="Assignment not found")
    org = db.get(Organization, assignment.organization_id)
    blockers = organization_operational_eligibility_blockers(db, org)
    if blockers:
        raise HTTPException(status_code=409, detail={
            "code": "ORGANIZATION_OPERATIONAL_ELIGIBILITY_INCOMPLETE", "missing": blockers,
        })
    return assignment, None, org


@router.get("/assignments/me")
def list_my_assignment_records(db: Session = Depends(get_db), current_user: User = Depends(require_roles("VOLUNTEER", "ORGANIZATION"))):
    if current_user.role.upper() == "VOLUNTEER":
        volunteer = db.query(Volunteer).filter_by(user_id=current_user.id).first()
        query = db.query(Assignment).filter_by(volunteer_id=volunteer.id if volunteer else -1)
    else:
        organization = organization_for_user(db, current_user.id)
        query = db.query(Assignment).filter_by(organization_id=organization.id if organization else -1)
    return query.order_by(Assignment.created_at.desc()).all()


@router.post("/assignments/{assignment_id}/accept")
def accept_assignment(assignment_id: int, db: Session = Depends(get_db), current_user: User = Depends(require_roles("VOLUNTEER", "ORGANIZATION"))):
    assignment, volunteer, organization = _assignment_for_actor(db, assignment_id, current_user)
    if assignment.status != "ASSIGNED":
        raise HTTPException(status_code=409, detail="Assignment is no longer awaiting acceptance")
    if volunteer and not volunteer_operationally_eligible(db, volunteer):
        raise HTTPException(status_code=403, detail="Volunteer is not currently operationally eligible")
    assignment.status = "ACCEPTED"
    assignment.accepted_at = datetime.now(timezone.utc)
    if volunteer:
        volunteer.availability_status = "ON_DUTY"
    db.add(AssignmentProgress(assignment_id=assignment.id, actor_user_id=current_user.id, progress_type="UPDATE", note="Assignment accepted", details={}))
    db.commit()
    db.refresh(assignment)
    return assignment


@router.post("/assignments/{assignment_id}/decline")
def decline_assignment(assignment_id: int, payload: AssignmentDecision, db: Session = Depends(get_db), current_user: User = Depends(require_roles("VOLUNTEER", "ORGANIZATION"))):
    if not payload.reason:
        raise HTTPException(status_code=422, detail="A decline reason is required")
    assignment, volunteer, organization = _assignment_for_actor(db, assignment_id, current_user)
    if assignment.status != "ASSIGNED":
        raise HTTPException(status_code=409, detail="Only unaccepted assignments can be declined")
    assignment.status, assignment.status_reason = "DECLINED", payload.reason
    if volunteer:
        volunteer.availability_status = "AVAILABLE"
    db.add(AssignmentProgress(assignment_id=assignment.id, actor_user_id=current_user.id, progress_type="UPDATE", note="Assignment declined", details={"reason": payload.reason}))
    db.commit()
    return {"assignment_id": assignment.id, "status": assignment.status}


@router.post("/assignments/{assignment_id}/start")
def start_assignment(assignment_id: int, db: Session = Depends(get_db), current_user: User = Depends(require_roles("VOLUNTEER", "ORGANIZATION"))):
    assignment, volunteer, organization = _assignment_for_actor(db, assignment_id, current_user)
    if assignment.status != "ACCEPTED":
        raise HTTPException(status_code=409, detail="Assignment must be accepted before work starts")
    if volunteer and not volunteer_operationally_eligible(db, volunteer, allow_on_duty=True):
        raise HTTPException(status_code=403, detail="Volunteer is not currently operationally eligible")
    allocation = db.get(Allocation, assignment.allocation_id)
    disaster = db.get(DisasterEvent, db.get(ReliefRequest, allocation.request_id).disaster_id)
    if disaster.status in {"DRAFT", "CLOSED"}:
        raise HTTPException(status_code=409, detail="This operation cannot start for a closed or inactive disaster")
    assignment.status, assignment.started_at = "IN_PROGRESS", datetime.now(timezone.utc)
    request = db.query(ReliefRequest).filter_by(id=allocation.request_id).with_for_update().one()
    previous_status = request.status
    if previous_status != "IN_PROGRESS":
        request.status = "IN_PROGRESS"
        append_authorized_workflow_status(db, request, previous_status=previous_status,
            new_status="IN_PROGRESS", actor_id=current_user.id, operation="responder assignment start")
    db.add(AssignmentProgress(assignment_id=assignment.id, actor_user_id=current_user.id, progress_type="STARTED", note="Assignment started", details={}))
    db.commit()
    return {"assignment_id": assignment.id, "status": assignment.status}


@router.post("/assignments/{assignment_id}/progress")
def add_assignment_progress(assignment_id: int, payload: AssignmentProgressCreate, db: Session = Depends(get_db), current_user: User = Depends(require_roles("VOLUNTEER", "ORGANIZATION"))):
    assignment, volunteer, organization = _assignment_for_actor(db, assignment_id, current_user)
    if assignment.status not in {"ACCEPTED", "IN_PROGRESS", "PARTIALLY_COMPLETED"}:
        raise HTTPException(status_code=409, detail="Assignment does not accept progress updates")
    row = AssignmentProgress(assignment_id=assignment.id, actor_user_id=current_user.id, **payload.model_dump())
    db.add(row)
    db.commit()
    db.refresh(row)
    return {"id": row.id, "assignment_id": assignment.id, "created_at": row.created_at}


@router.post("/assignments/{assignment_id}/delivery-otp", status_code=202)
def request_delivery_otp(assignment_id: int, db: Session = Depends(get_db), current_user: User = Depends(require_roles("CITIZEN"))):
    if not phone_verification(db, current_user).is_genuine:
        raise HTTPException(status_code=403, detail="A verified recipient phone number is required for delivery OTP")
    # Lock the parent assignment first so concurrent resend requests serialize
    # even when there is not yet an OTP row to lock.
    assignment = db.query(Assignment).filter_by(id=assignment_id).with_for_update().first()
    allocation = db.get(Allocation, assignment.allocation_id) if assignment else None
    request = db.get(ReliefRequest, allocation.request_id) if allocation else None
    if not request or request.citizen_id != db.query(Citizen.id).filter_by(user_id=current_user.id).scalar():
        raise HTTPException(status_code=404, detail="Delivery record not found")
    now = datetime.now(timezone.utc)
    previous = db.query(DeliveryOTPChallenge).filter_by(assignment_id=assignment.id, recipient_user_id=current_user.id).order_by(DeliveryOTPChallenge.id.desc()).with_for_update().first()
    if previous and previous.created_at and (now - (previous.created_at.replace(tzinfo=timezone.utc) if previous.created_at.tzinfo is None else previous.created_at)).total_seconds() < 60:
        raise HTTPException(status_code=429, detail="Please wait before requesting another delivery code")
    if previous and previous.status == "PENDING":
        previous.status = "REVOKED"
    code = f"{secrets.randbelow(1_000_000):06d}"
    try:
        delivery = get_otp_provider().send_code(phone=current_user.phone, code=code)
    except ProviderUnavailable as exc:
        db.rollback()
        raise HTTPException(status_code=503, detail="Delivery verification channel is not configured") from exc
    challenge = DeliveryOTPChallenge(assignment_id=assignment.id, recipient_user_id=current_user.id,
        token_digest=purpose_secret_digest("delivery-otp", f"delivery:{assignment.id}:{current_user.id}:{code}"), expires_at=now + timedelta(minutes=5))
    db.add(challenge)
    db.commit()
    return {"status": "SIMULATED" if delivery == "SIMULATED" else "SENT", "expires_in_seconds": 300, "delivery_mode": "MOCK" if delivery == "SIMULATED" else "PROVIDER"}


@router.post("/assignments/{assignment_id}/delivery-confirmation")
def confirm_delivery(assignment_id: int, payload: DeliveryConfirm, db: Session = Depends(get_db), current_user: User = Depends(require_roles("CITIZEN"))):
    now = datetime.now(timezone.utc)
    assignment = db.query(Assignment).filter_by(id=assignment_id).with_for_update().first()
    challenge = db.query(DeliveryOTPChallenge).filter_by(assignment_id=assignment_id, recipient_user_id=current_user.id, status="PENDING").order_by(DeliveryOTPChallenge.id.desc()).with_for_update().first()
    allocation = db.get(Allocation, assignment.allocation_id) if assignment else None
    request = db.get(ReliefRequest, allocation.request_id) if allocation else None
    citizen_id = db.query(Citizen.id).filter_by(user_id=current_user.id).scalar()
    if not challenge or not request or request.citizen_id != citizen_id:
        raise HTTPException(status_code=404, detail="Delivery record not found")
    if challenge.expires_at <= now:
        challenge.status = "EXPIRED"
        db.commit()
        raise HTTPException(status_code=409, detail="Delivery code expired")
    if challenge.attempts >= 5:
        challenge.status = "LOCKED"
        db.commit()
        raise HTTPException(status_code=429, detail="Delivery code attempts exceeded")
    expected = f"delivery:{assignment.id}:{current_user.id}:{payload.code}"
    if not verify_purpose_secret_digest("delivery-otp", expected, challenge.token_digest):
        challenge.attempts += 1
        if challenge.attempts >= 5:
            challenge.status = "LOCKED"
        db.commit()
        raise HTTPException(status_code=400, detail="Invalid delivery code")
    item = db.query(AllocationItem).filter_by(id=payload.allocation_item_id, allocation_id=allocation.id).with_for_update().first()
    if not item or payload.quantity_delivered > item.dispatched_quantity - item.delivered_quantity:
        raise HTTPException(status_code=409, detail="Delivered quantity exceeds dispatched quantity")
    if db.query(DeliveryConfirmation.id).filter_by(confirmed_by=current_user.id, idempotency_key=payload.idempotency_key).first():
        raise HTTPException(status_code=409, detail="Delivery confirmation already recorded")
    inventory = db.query(Inventory).filter_by(id=item.inventory_id).with_for_update().one()
    reservation = db.query(ResourceReservation).filter_by(allocation_item_id=item.id).with_for_update().one()
    item.delivered_quantity += payload.quantity_delivered
    inventory.dispatched_quantity -= payload.quantity_delivered
    inventory.distributed_quantity += payload.quantity_delivered
    reservation.distributed_quantity += payload.quantity_delivered
    reservation.status = "DISTRIBUTED" if reservation.distributed_quantity == reservation.quantity else "PARTIALLY_DISTRIBUTED"
    db.add(InventoryMovement(inventory_id=inventory.id, organization_id=inventory.organization_id, actor_user_id=current_user.id,
        movement_type="DISTRIBUTED", quantity=payload.quantity_delivered, reason="Recipient-verified delivery",
        idempotency_key=payload.idempotency_key, allocation_id=allocation.id, reservation_id=reservation.id))
    db.add(DeliveryConfirmation(allocation_item_id=item.id, assignment_id=assignment.id, confirmed_by=current_user.id,
        quantity_delivered=payload.quantity_delivered, idempotency_key=payload.idempotency_key, verification_method="OTP"))
    challenge.status, challenge.consumed_at = "VERIFIED", now
    if all(x.delivered_quantity == x.quantity for x in db.query(AllocationItem).filter_by(allocation_id=allocation.id).all()):
        assignment.status, assignment.completed_at = "COMPLETED", now
        allocation.status = "COMPLETED"
        if allocation.volunteer_id:
            volunteer = db.query(Volunteer).filter_by(id=allocation.volunteer_id).with_for_update().first()
            if volunteer and volunteer.availability_status == "ON_DUTY":
                volunteer.availability_status = "AVAILABLE"
        vehicle_id = (allocation.allocation_details or {}).get("vehicle_id") if isinstance(allocation.allocation_details, dict) else None
        if vehicle_id:
            vehicle = db.query(Vehicle).filter_by(id=vehicle_id).with_for_update().first()
            if vehicle and vehicle.availability_status == "IN_USE":
                vehicle.availability_status = "AVAILABLE"
        previous = request.status
        request.status = "COMPLETED"
        append_authorized_workflow_status(db, request, previous_status=previous, new_status="COMPLETED", actor_id=current_user.id, operation="recipient-verified delivery completion")
    else:
        assignment.status = "PARTIALLY_COMPLETED"
        if request.status != "PARTIALLY_FULFILLED":
            previous = request.status
            request.status = "PARTIALLY_FULFILLED"
            append_authorized_workflow_status(db, request, previous_status=previous, new_status="PARTIALLY_FULFILLED", actor_id=current_user.id, operation="recipient-verified partial delivery")
    db.add(AssignmentProgress(assignment_id=assignment.id, actor_user_id=current_user.id, progress_type="COMPLETION_EVIDENCE",
        note="Recipient verified delivery", details={"allocation_item_id": item.id, "quantity_delivered": payload.quantity_delivered}))
    db.commit()
    return {"assignment_reference": assignment.public_reference_id, "delivered_quantity": payload.quantity_delivered,
        "remaining_quantity": item.quantity - item.delivered_quantity, "assignment_status": assignment.status}


@router.post("/delivery-confirmations/manual", status_code=201)
def manual_delivery_confirmation(payload: ManualDeliveryConfirm, db: Session = Depends(get_db), current_user: User = Depends(require_roles("ADMIN"))):
    assignment = db.query(Assignment).filter_by(id=payload.assignment_id).with_for_update().first()
    allocation = db.get(Allocation, assignment.allocation_id) if assignment else None
    item = db.query(AllocationItem).filter_by(id=payload.allocation_item_id, allocation_id=allocation.id if allocation else -1).with_for_update().first()
    if not item or payload.quantity_delivered > item.dispatched_quantity - item.delivered_quantity:
        raise HTTPException(status_code=409, detail="Manual confirmation exceeds dispatched quantity")
    if db.query(DeliveryConfirmation.id).filter_by(confirmed_by=current_user.id, idempotency_key=payload.idempotency_key).first():
        raise HTTPException(status_code=409, detail="Delivery confirmation already recorded")
    inventory = db.query(Inventory).filter_by(id=item.inventory_id).with_for_update().one()
    reservation = db.query(ResourceReservation).filter_by(allocation_item_id=item.id).with_for_update().one()
    item.delivered_quantity += payload.quantity_delivered
    inventory.dispatched_quantity -= payload.quantity_delivered
    inventory.distributed_quantity += payload.quantity_delivered
    reservation.distributed_quantity += payload.quantity_delivered
    reservation.status = "DISTRIBUTED" if reservation.distributed_quantity == reservation.quantity else "PARTIALLY_DISTRIBUTED"
    db.add(DeliveryConfirmation(allocation_item_id=item.id, assignment_id=assignment.id, confirmed_by=current_user.id,
        quantity_delivered=payload.quantity_delivered, idempotency_key=payload.idempotency_key,
        verification_method="ADMIN_MANUAL", manual_reason=payload.reason))
    db.add(InventoryMovement(inventory_id=inventory.id, organization_id=inventory.organization_id, actor_user_id=current_user.id,
        movement_type="DISTRIBUTED", quantity=payload.quantity_delivered, reason=payload.reason,
        idempotency_key=payload.idempotency_key, allocation_id=allocation.id, reservation_id=reservation.id))
    if all(x.delivered_quantity == x.quantity for x in db.query(AllocationItem).filter_by(allocation_id=allocation.id).all()):
        assignment.status, assignment.completed_at, allocation.status = "COMPLETED", datetime.now(timezone.utc), "COMPLETED"
        if allocation.volunteer_id:
            volunteer = db.query(Volunteer).filter_by(id=allocation.volunteer_id).with_for_update().first()
            if volunteer and volunteer.availability_status == "ON_DUTY":
                volunteer.availability_status = "AVAILABLE"
        vehicle_id = (allocation.allocation_details or {}).get("vehicle_id") if isinstance(allocation.allocation_details, dict) else None
        if vehicle_id:
            vehicle = db.query(Vehicle).filter_by(id=vehicle_id).with_for_update().first()
            if vehicle and vehicle.availability_status == "IN_USE":
                vehicle.availability_status = "AVAILABLE"
        relief_request = db.query(ReliefRequest).filter_by(id=allocation.request_id).with_for_update().one()
        previous = relief_request.status
        relief_request.status = "COMPLETED"
        append_authorized_workflow_status(db, relief_request, previous_status=previous, new_status="COMPLETED", actor_id=current_user.id, operation="administrator-manual delivery verification")
    else:
        assignment.status = "PARTIALLY_COMPLETED"
        relief_request = db.query(ReliefRequest).filter_by(id=allocation.request_id).with_for_update().one()
        if relief_request.status != "PARTIALLY_FULFILLED":
            previous = relief_request.status
            relief_request.status = "PARTIALLY_FULFILLED"
            append_authorized_workflow_status(db, relief_request, previous_status=previous, new_status="PARTIALLY_FULFILLED", actor_id=current_user.id, operation="administrator-manual partial delivery verification")
    db.add(AssignmentProgress(assignment_id=assignment.id, actor_user_id=current_user.id, progress_type="COMPLETION_EVIDENCE",
        note="Administrator manually verified delivery", details={"allocation_item_id": item.id, "quantity_delivered": payload.quantity_delivered}))
    record_audit_log(db=db, user_id=current_user.id, action="DELIVERY_MANUALLY_VERIFIED", entity_type="Assignment",
        entity_id=assignment.id, description=f"Manual delivery verification recorded; reason: {payload.reason}")
    db.commit()
    return {"assignment_reference": assignment.public_reference_id, "verified_by": current_user.id, "quantity_delivered": payload.quantity_delivered}


@router.get("/operations/summary")
def operational_summary(disaster_id: int | None = None, db: Session = Depends(get_db), current_user: User = Depends(require_roles("ADMIN", "RELIEF_COORDINATOR"))):
    assignments = db.query(Assignment)
    if disaster_id is not None:
        assignments = assignments.join(Allocation, Assignment.allocation_id == Allocation.id).join(ReliefRequest, Allocation.request_id == ReliefRequest.id).filter(ReliefRequest.disaster_id == disaster_id)
    assignment_rows = assignments.all()
    inventory_query = db.query(Inventory)
    movement_join = db.query(InventoryMovement).join(Inventory, InventoryMovement.inventory_id == Inventory.id)
    if disaster_id is not None:
        inventory_query = inventory_query.join(ResourceReservation, ResourceReservation.inventory_id == Inventory.id).filter(ResourceReservation.allocation_id.in_(db.query(Allocation.id).join(ReliefRequest).filter(ReliefRequest.disaster_id == disaster_id)))
        movement_join = movement_join.filter(InventoryMovement.allocation_id.in_(db.query(Allocation.id).join(ReliefRequest).filter(ReliefRequest.disaster_id == disaster_id)))
    inventory_rows = inventory_query.distinct().all()
    return {
        "assignments_by_status": {status: sum(row.status == status for row in assignment_rows) for status in sorted({row.status for row in assignment_rows})},
        "inventory": {"available": sum(row.available_quantity for row in inventory_rows),
            "reserved": sum(row.reserved_quantity for row in inventory_rows),
            "dispatched": sum(row.dispatched_quantity for row in inventory_rows),
            "distributed": sum(row.distributed_quantity for row in inventory_rows),
            "damaged": sum(row.damaged_quantity for row in inventory_rows)},
        "offers": db.query(DisasterSupportOffer).filter(DisasterSupportOffer.disaster_id == disaster_id).count() if disaster_id else db.query(DisasterSupportOffer).count(),
        "vehicles_available": db.query(Vehicle).filter(Vehicle.availability_status == "AVAILABLE", Vehicle.operational_status == "OPERATIONAL", Vehicle.verification_status == "VERIFIED").count(),
        "shelter_capacity_available": sum(max(0, row.total_capacity-row.current_occupancy-row.reserved_occupancy) for row in db.query(Shelter).filter(Shelter.status == "ACTIVE", Shelter.operational_status == "OPERATIONAL", Shelter.operationally_suitable.is_(True)).all()),
        "shortage_recommendations": "Use the per-request recommendations endpoint for live category-specific shortage analysis.",
    }


@router.post("/reservations/{reservation_id}/return")
def confirm_resource_return(reservation_id: int, payload: ResourceReturnConfirm, db: Session = Depends(get_db), current_user: User = Depends(require_roles("ADMIN"))):
    reservation_key = db.query(ResourceReservation).filter_by(id=reservation_id).first()
    if not reservation_key or not reservation_key.allocation_item_id:
        raise HTTPException(status_code=404, detail="Resource reservation not found")
    movement_key = db.query(InventoryMovement).filter_by(organization_id=db.get(Inventory, reservation_key.inventory_id).organization_id,
        idempotency_key=payload.idempotency_key).first()
    if movement_key:
        if movement_key.reservation_id == reservation_id and movement_key.quantity == payload.quantity and movement_key.reason == payload.reason and movement_key.movement_type == "RETURNED":
            return {"reservation_id": reservation_id, "status": "RETURNED", "movement_id": movement_key.id}
        raise HTTPException(status_code=409, detail="Idempotency key was used for a different return")
    inventory = db.query(Inventory).filter_by(id=reservation_key.inventory_id).with_for_update().one()
    item = db.query(AllocationItem).filter_by(id=reservation_key.allocation_item_id).with_for_update().one()
    reservation = db.query(ResourceReservation).filter_by(id=reservation_id).with_for_update().one()
    remaining_dispatch = reservation.dispatched_quantity - reservation.distributed_quantity - reservation.returned_quantity
    if payload.quantity > remaining_dispatch:
        raise HTTPException(status_code=409, detail="Return quantity exceeds undistributed dispatched stock")
    inventory.dispatched_quantity -= payload.quantity
    inventory.available_quantity += payload.quantity
    item.returned_quantity += payload.quantity
    reservation.returned_quantity += payload.quantity
    if reservation.returned_quantity + reservation.distributed_quantity == reservation.quantity:
        reservation.status = "RETURNED" if reservation.returned_quantity else "DISTRIBUTED"
    db.add(InventoryMovement(inventory_id=inventory.id, organization_id=inventory.organization_id,
        actor_user_id=current_user.id, movement_type="RETURNED", quantity=payload.quantity, reason=payload.reason,
        idempotency_key=payload.idempotency_key, allocation_id=reservation.allocation_id, reservation_id=reservation.id))
    assignment_id = db.query(Assignment.id).filter_by(allocation_id=reservation.allocation_id).scalar()
    if assignment_id:
        db.add(AssignmentProgress(assignment_id=assignment_id, actor_user_id=current_user.id,
            progress_type="UPDATE", note="Physical resource return verified", details={"reservation_id": reservation.id, "quantity": payload.quantity}))
    record_audit_log(db=db, user_id=current_user.id, action="RESOURCE_RETURN_VERIFIED", entity_type="ResourceReservation",
        entity_id=reservation.id, description=f"Returned quantity {payload.quantity}; reason: {payload.reason}")
    db.commit()
    return {"reservation_id": reservation.id, "returned_quantity": reservation.returned_quantity, "remaining_dispatched": remaining_dispatch-payload.quantity}


# 2. Get all allocations
@router.get(
    "/",
    response_model=list[AllocationResponse]
)
def get_all_allocations(
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    )
):
    allocations = db.query(Allocation).order_by(Allocation.created_at.desc()).all()
    if not allocations:
        return []
    allocation_ids = [item.id for item in allocations]
    request_ids = {item.request_id for item in allocations}
    request_references = {
        row.id: row.public_reference_id
        for row in db.query(ReliefRequest).filter(ReliefRequest.id.in_(request_ids)).all()
    }
    reservations_by_allocation: dict[int, list[dict]] = {}
    for reservation in db.query(ResourceReservation).filter(
        ResourceReservation.allocation_id.in_(allocation_ids)
    ).order_by(ResourceReservation.id).all():
        reservations_by_allocation.setdefault(reservation.allocation_id, []).append({
            "status": reservation.status,
            "quantity": reservation.quantity,
            "dispatched_quantity": reservation.dispatched_quantity,
            "distributed_quantity": reservation.distributed_quantity,
            "returned_quantity": reservation.returned_quantity,
        })
    assignments_by_allocation: dict[int, list[dict]] = {}
    for assignment in db.query(Assignment).filter(
        Assignment.allocation_id.in_(allocation_ids)
    ).order_by(Assignment.id).all():
        assignments_by_allocation.setdefault(assignment.allocation_id, []).append({
            "public_reference_id": assignment.public_reference_id,
            "status": assignment.status,
        })
    return [{
        "id": allocation.id,
        "public_reference_id": allocation.public_reference_id,
        "request_id": allocation.request_id,
        "request_reference_id": request_references.get(allocation.request_id),
        "approval_request_id": allocation.approval_request_id,
        "shelter_id": allocation.shelter_id,
        "volunteer_id": allocation.volunteer_id,
        "approved_by": allocation.approved_by,
        "allocation_details": allocation.allocation_details,
        "status": allocation.status,
        "dispatch_status": allocation.status if allocation.status == "DISPATCHED" else "NOT_DISPATCHED",
        "reservation_statuses": reservations_by_allocation.get(allocation.id, []),
        "assignment_statuses": assignments_by_allocation.get(allocation.id, []),
        "created_at": allocation.created_at,
    } for allocation in allocations]


@router.get("/me", response_model=list[VolunteerAssignmentResponse])
def get_my_assignments(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("VOLUNTEER")),
):
    """Return only assignments belonging to the authenticated volunteer."""
    rows = (
        db.query(Allocation, ReliefRequest)
        .join(Volunteer, Allocation.volunteer_id == Volunteer.id)
        .join(ReliefRequest, Allocation.request_id == ReliefRequest.id)
        .filter(Volunteer.user_id == current_user.id)
        .order_by(Allocation.created_at.desc(), Allocation.id.desc())
        .all()
    )
    return [
        {"id": allocation.id, "request_id": request.id, "status": allocation.status,
         "created_at": allocation.created_at, "location": request.location,
         "description": request.description, "people_count": request.people_count,
         "assistance_type": request.assistance_type}
        for allocation, request in rows
    ]


# 3. Get allocations for a particular request
@router.get(
    "/request/{request_id}",
    response_model=list[AllocationResponse]
)
def get_allocations_by_request(
    request_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    )
):
    relief_request = db.query(ReliefRequest).filter(
        ReliefRequest.id == request_id
    ).first()

    if not relief_request:
        raise HTTPException(
            status_code=404,
            detail="Relief request not found"
        )

    return db.query(Allocation).filter(
        Allocation.request_id == request_id
    ).all()


# 4. Get allocations assigned to a volunteer
@router.get(
    "/volunteer/{volunteer_id}",
    response_model=list[AllocationResponse]
)
def get_allocations_by_volunteer(
    volunteer_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    )
):
    volunteer = db.query(Volunteer).filter(
        Volunteer.id == volunteer_id
    ).first()

    if not volunteer:
        raise HTTPException(
            status_code=404,
            detail="Volunteer not found"
        )

    return db.query(Allocation).filter(
        Allocation.volunteer_id == volunteer_id
    ).all()


# 5. Get allocations assigned to a shelter
@router.get(
    "/shelter/{shelter_id}",
    response_model=list[AllocationResponse]
)
def get_allocations_by_shelter(
    shelter_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    )
):
    shelter = db.query(Shelter).filter(
        Shelter.id == shelter_id
    ).first()

    if not shelter:
        raise HTTPException(
            status_code=404,
            detail="Shelter not found"
        )

    return db.query(Allocation).filter(
        Allocation.shelter_id == shelter_id
    ).all()


# 6. Get an allocation by ID
@router.get(
    "/{allocation_id}",
    response_model=AllocationResponse
)
def get_allocation_by_id(
    allocation_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    )
):
    allocation = db.query(Allocation).filter(
        Allocation.id == allocation_id
    ).first()

    if not allocation:
        raise HTTPException(
            status_code=404,
            detail="Allocation not found"
        )

    return allocation


# 7. Update an allocation
# Approved allocation assignments are immutable through this endpoint.
# Reassignment requires a separate human-approved workflow.
@router.put(
    "/{allocation_id}",
    response_model=AllocationResponse
)
def update_allocation(
    allocation_id: int,
    payload: AllocationUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    )
):
    allocation = db.query(Allocation).filter(
        Allocation.id == allocation_id
    ).first()

    if allocation is None:
        raise HTTPException(
            status_code=404,
            detail="Allocation not found"
        )

    update_data = payload.model_dump(exclude_unset=True)

    # Never allow changes to a previously approved allocation plan.
    if update_data:
        raise HTTPException(
            status_code=409,
            detail=(
                "Approved allocation assignments cannot be modified "
                "through this endpoint. A new human-approved "
                "reassignment workflow is required."
            ),
        )

    # An empty update does not change the allocation.
    return allocation


# 8. Update allocation status
@router.patch(
    "/{allocation_id}/status",
    response_model=AllocationResponse
)
def update_allocation_status(
    allocation_id: int,
    payload: AllocationStatusUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    )
):
    # Lock the allocation row to serialize concurrent status updates.
    allocation = (
        db.query(Allocation)
        .filter(Allocation.id == allocation_id)
        .with_for_update()
        .first()
    )

    if allocation is None:
        raise HTTPException(
            status_code=404,
            detail="Allocation not found"
        )

    # Execution and completion are driven by dispatch and recipient-confirmed
    # delivery endpoints. This generic endpoint is cancellation-only.
    allowed_transitions = {"APPROVED": {"CANCELLED"}, "DISPATCHED": set(), "IN_PROGRESS": set(), "COMPLETED": set(), "CANCELLED": set()}

    current_status = allocation.status
    next_status = payload.status

    if next_status not in allowed_transitions.get(
        current_status, set()
    ):
        raise HTTPException(
            status_code=409,
            detail=(
                f"Invalid allocation status transition: "
                f"{current_status} -> {next_status}"
            ),
        )

    if next_status == "COMPLETED":
        raise HTTPException(status_code=409, detail="Completion requires verified delivery for every approved allocation item")

    # Cancellation releases shelter capacity in the
    # same database transaction as the status change.
    if next_status == "CANCELLED":
        if not isinstance(allocation.allocation_details, dict):
            raise HTTPException(
                status_code=409,
                detail="Stored allocation details are invalid",
            )

        relief_request = (
            db.query(ReliefRequest)
            .filter(ReliefRequest.id == allocation.request_id)
            .with_for_update()
            .first()
        )

        if relief_request is None:
            raise HTTPException(
                status_code=409,
                detail="Related relief request is missing",
            )

        if allocation.status != "APPROVED":
            raise HTTPException(status_code=409, detail="Dispatched or in-progress allocation requires explicit return and reconciliation before cancellation")

        dispatched = db.query(ResourceReservation.id).filter(ResourceReservation.allocation_id == allocation.id,
            ResourceReservation.dispatched_quantity > ResourceReservation.distributed_quantity).first()
        if dispatched:
            raise HTTPException(status_code=409, detail="Dispatched resources require physical return or reconciliation before cancellation")

        if allocation.shelter_id is not None:
            shelter = (
                db.query(Shelter)
                .filter(Shelter.id == allocation.shelter_id)
                .with_for_update()
                .first()
            )

            if shelter is None:
                raise HTTPException(
                    status_code=409,
                    detail="Assigned shelter is missing",
                )

            required_spaces = relief_request.people_count

            if shelter.reserved_occupancy < required_spaces:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "Shelter occupancy is inconsistent "
                        "with the allocation reservation"
                    ),
                )

            shelter.reserved_occupancy -= required_spaces

        # Cancelled allocations cannot be reused through
        # the existing allocation creation workflow.
        previous_request_status = relief_request.status
        relief_request.status = "CANCELLED"
        append_authorized_workflow_status(
            db, relief_request, previous_status=previous_request_status,
            new_status="CANCELLED", actor_id=current_user.id,
            operation="authorized allocation cancellation",
        )

    if next_status == "CANCELLED" and allocation.volunteer_id is not None:
        volunteer = (
            db.query(Volunteer)
            .filter(Volunteer.id == allocation.volunteer_id)
            .with_for_update()
            .first()
        )
        if volunteer is not None and volunteer.availability_status == "ON_DUTY":
            volunteer.availability_status = "AVAILABLE"

    if next_status == "CANCELLED":
        # Match creation's shelter → volunteer → vehicle → inventory lock order.
        release_inventory(db=db, allocation_details=allocation.allocation_details)
        for reservation in db.query(ResourceReservation).filter_by(allocation_id=allocation.id).with_for_update().all():
            reservation.status = "RELEASED"
            db.add(InventoryMovement(inventory_id=reservation.inventory_id,
                organization_id=db.get(Inventory, reservation.inventory_id).organization_id,
                actor_user_id=current_user.id, movement_type="RELEASED", quantity=reservation.quantity,
                reason="Approved allocation cancelled before dispatch", idempotency_key=f"release:{reservation.id}",
                allocation_id=allocation.id, reservation_id=reservation.id))

    allocation.status = next_status

    if next_status == "CANCELLED":
        record_audit_log(
            db=db,
            user_id=current_user.id,
            action="ALLOCATION_CANCELLED",
            entity_type="Allocation",
            entity_id=allocation.id,
            description=(
                f"Allocation {allocation.id} cancelled for "
                f"relief request {allocation.request_id}; "
                f"previous status: {current_status}"
            ),
        )

    try:
        db.commit()
    except Exception:
        db.rollback()
        raise

    db.refresh(allocation)

    return allocation
