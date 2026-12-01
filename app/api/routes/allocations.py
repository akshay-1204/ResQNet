
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.database.db import get_db
from app.models.models import (
    Allocation,
    ApprovalRequest,
    Inventory,
    Vehicle,
    ReliefRequest,
    Shelter,
    Volunteer,
    User,
)
from app.schemas.allocation import (
    AllocationCreate,
    AllocationUpdate,
    AllocationStatusUpdate,
    AllocationResponse
)
from app.core.dependencies import require_roles
from app.api.routes.audit_logs import record_audit_log

router = APIRouter(
    prefix="/allocations",
    tags=["Allocations"]
)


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

    available_spaces = (
        shelter.total_capacity - shelter.current_occupancy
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
def validate_volunteer(db: Session, volunteer_id: int):
    volunteer = db.query(Volunteer).filter(
        Volunteer.id == volunteer_id
    ).with_for_update().first()

    if not volunteer:
        raise HTTPException(
            status_code=404,
            detail="Volunteer not found"
        )

    if volunteer.verification_status != "VERIFIED":
        raise HTTPException(
            status_code=409,
            detail="Volunteer must be verified before assignment"
        )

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
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    )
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

    # A request must be approved and not already allocated.
    if relief_request.status != "APPROVED":
        raise HTTPException(
            status_code=409,
            detail="Relief request is not awaiting allocation"
        )

    existing = (
        db.query(Allocation.id)
        .filter(Allocation.request_id == payload.request_id)
        .first()
    )

    if existing is not None:
        raise HTTPException(
            status_code=409,
            detail="An allocation already exists for this request"
        )

    # Require an actual, recorded human approval.
    approvals = (
        db.query(ApprovalRequest)
        .filter(
            ApprovalRequest.request_id == payload.request_id,
            ApprovalRequest.approval_type == "ALLOCATION",
            ApprovalRequest.decision == "APPROVED",
            ApprovalRequest.approved_by.is_not(None),
            ApprovalRequest.decided_at.is_not(None),
        )
        .order_by(ApprovalRequest.id.desc())
        .all()
    )

    if not approvals:
        raise HTTPException(
            status_code=409,
            detail="No human-approved allocation plan exists"
        )

    expected_plan = {
        "shelter_id": payload.shelter_id,
        "volunteer_id": payload.volunteer_id,
        "allocation_details": payload.allocation_details,
    }

    # Compare JSON without depending on dictionary key order.
    # Reject plans with missing or additional fields.
    from json import dumps

    expected_json = dumps(expected_plan, sort_keys=True)

    matching_approval = None

    for approval in approvals:
        plan = approval.proposed_plan

        if not isinstance(plan, dict):
            continue

        if set(plan.keys()) != set(expected_plan.keys()):
            continue

        if dumps(plan, sort_keys=True) == expected_json:
            matching_approval = approval
            break

    if matching_approval is None:
        raise HTTPException(
            status_code=409,
            detail="Allocation does not match a human-approved plan"
        )

    reserved_shelter = None

    if payload.shelter_id is not None:
        reserved_shelter = validate_shelter(
            db,
            payload.shelter_id,
            required_spaces=relief_request.people_count,
        )

    assigned_volunteer = None
    if payload.volunteer_id is not None:
        assigned_volunteer = validate_volunteer(db, payload.volunteer_id)

    if not isinstance(payload.allocation_details, dict):
        raise HTTPException(
            status_code=422,
            detail="allocation_details must be a JSON object",
        )

    for key, value in payload.allocation_details.items():
        if key == "vehicle_id":
            if type(value) is not int or value <= 0:
                raise HTTPException(status_code=422, detail="vehicle_id must be a positive integer")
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

    reserve_inventory(
        db=db,
        allocation_details=payload.allocation_details,
    )

    # Reserve the full group's shelter capacity in the
    # same transaction as allocation creation.
    if reserved_shelter is not None:
        reserved_shelter.current_occupancy += (
            relief_request.people_count
        )

    if assigned_volunteer is not None:
        assigned_volunteer.availability_status = "ON_DUTY"

    if vehicle is not None:
        vehicle.availability_status = "IN_USE"

    allocation = Allocation(
        request_id=payload.request_id,
        shelter_id=payload.shelter_id,
        volunteer_id=payload.volunteer_id,
        approved_by=matching_approval.approved_by,
        allocation_details=payload.allocation_details,
    )

    db.add(allocation)
    relief_request.status = "ALLOCATED"

    # Obtain the allocation ID before writing the audit event.
    # This remains inside the current database transaction.
    db.flush()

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

    try:
        db.commit()
    except Exception:
        db.rollback()
        raise

    db.refresh(allocation)

    return allocation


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
    return db.query(Allocation).order_by(
        Allocation.created_at.desc()
    ).all()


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

    allowed_transitions = {
        "APPROVED": {"IN_PROGRESS", "CANCELLED"},
        "IN_PROGRESS": {"COMPLETED", "CANCELLED"},
        "COMPLETED": set(),
        "CANCELLED": set(),
    }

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
        relief_request = (
            db.query(ReliefRequest)
            .filter(ReliefRequest.id == allocation.request_id)
            .with_for_update()
            .first()
        )
        if relief_request is None or relief_request.status != "ALLOCATED":
            raise HTTPException(status_code=409, detail="Relief request is not allocated")
        relief_request.status = "COMPLETED"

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

            if shelter.current_occupancy < required_spaces:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "Shelter occupancy is inconsistent "
                        "with the allocation reservation"
                    ),
                )

            shelter.current_occupancy -= required_spaces

        # Cancelled allocations cannot be reused through
        # the existing allocation creation workflow.
        relief_request.status = "CANCELLED"

    if next_status in {"CANCELLED", "COMPLETED"} and allocation.volunteer_id is not None:
        volunteer = (
            db.query(Volunteer)
            .filter(Volunteer.id == allocation.volunteer_id)
            .with_for_update()
            .first()
        )
        if volunteer is None or volunteer.availability_status != "ON_DUTY":
            raise HTTPException(status_code=409, detail="Volunteer assignment is inconsistent")
        volunteer.availability_status = "AVAILABLE"

    if next_status in {"CANCELLED", "COMPLETED"} and isinstance(allocation.allocation_details, dict):
        vehicle_id = allocation.allocation_details.get("vehicle_id")
        if vehicle_id is not None:
            if type(vehicle_id) is not int or vehicle_id <= 0:
                raise HTTPException(status_code=409, detail="Stored vehicle assignment is invalid")
            vehicle = db.query(Vehicle).filter(Vehicle.id == vehicle_id).with_for_update().first()
            if vehicle is None or vehicle.availability_status != "IN_USE":
                raise HTTPException(status_code=409, detail="Vehicle assignment is inconsistent")
            vehicle.availability_status = "AVAILABLE"

    if next_status == "CANCELLED":
        # Match creation's shelter → volunteer → vehicle → inventory lock order.
        release_inventory(db=db, allocation_details=allocation.allocation_details)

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
