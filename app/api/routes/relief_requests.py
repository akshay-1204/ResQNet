
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from app.database.db import get_db
from app.models.models import (
    ReliefRequest,
    Citizen,
    DisasterEvent,
    Allocation,
    ApprovalRequest,
    User
)
from app.schemas.relief import (
    ReliefRequestCreate,
    ReliefRequestUpdate,
    ReliefRequestStatusUpdate,
    ReliefRequestPriorityUpdate,
    ReliefRequestResponse
)
from app.schemas.allocation import AllocationResponse
from app.core.dependencies import require_roles
from app.services.notification_service import (
    record_request_received_notification,
)

router = APIRouter(
    prefix="/relief-requests",
    tags=["Relief Requests"]
)


# Helper: Find the citizen profile of the logged-in user.
def get_citizen_profile(db: Session, user_id: int):
    citizen = db.query(Citizen).filter(
        Citizen.user_id == user_id
    ).first()

    if not citizen:
        raise HTTPException(
            status_code=404,
            detail="Citizen profile not found. Create your citizen profile first."
        )

    return citizen


# 1. Create a relief request
@router.post(
    "/",
    response_model=ReliefRequestResponse,
    status_code=status.HTTP_201_CREATED
)
def create_relief_request(
    payload: ReliefRequestCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("CITIZEN"))
):
    citizen = get_citizen_profile(db, current_user.id)

    disaster = db.query(DisasterEvent).filter(
        DisasterEvent.id == payload.disaster_id
    ).first()

    if not disaster:
        raise HTTPException(
            status_code=404,
            detail="Disaster event not found"
        )

    if disaster.status in ["RESOLVED", "CLOSED"]:
        raise HTTPException(
            status_code=400,
            detail="Cannot submit a relief request for a resolved or closed disaster"
        )

    
    relief_request = ReliefRequest(
        citizen_id=citizen.id,
        disaster_id=payload.disaster_id,
        description=payload.description,
        location=payload.location,
        latitude=payload.latitude,
        longitude=payload.longitude,
        people_count=payload.people_count,
        assistance_type=payload.assistance_type
    )


    
    try:
        # Stage the new relief request.
        db.add(relief_request)

        # Generate the request ID without committing.
        db.flush()

        # Verify ownership and create an in-app notification.
        record_request_received_notification(
            db,
            user_id=current_user.id,
            request_id=relief_request.id,
        )

        # Save the request and notification together.
        db.commit()
        db.refresh(relief_request)

    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=400,
            detail=(
                "Could not create relief request. "
                "Check the supplied information."
            ),
        )

    except Exception:
        db.rollback()
        raise

    return relief_request



# 2. Get all relief requests (Admin / Relief Coordinator)
@router.get(
    "/",
    response_model=list[ReliefRequestResponse]
)
def get_all_relief_requests(
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    )
):
    return db.query(ReliefRequest).order_by(
        ReliefRequest.created_at.desc()
    ).all()


# 3. Get my relief requests
# Keep this route before /{request_id}.
@router.get(
    "/my-requests",
    response_model=list[ReliefRequestResponse]
)
def get_my_relief_requests(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("CITIZEN"))
):
    citizen = get_citizen_profile(db, current_user.id)

    return db.query(ReliefRequest).filter(
        ReliefRequest.citizen_id == citizen.id
    ).order_by(
        ReliefRequest.created_at.desc()
    ).all()


# 4. Get a relief request by ID
@router.get(
    "/{request_id}",
    response_model=ReliefRequestResponse
)
def get_relief_request_by_id(
    request_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles(
            "ADMIN", "RELIEF_COORDINATOR", "CITIZEN"
        )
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

    if current_user.role.upper() == "CITIZEN":
        citizen = get_citizen_profile(db, current_user.id)

        if relief_request.citizen_id != citizen.id:
            raise HTTPException(
                status_code=403,
                detail="You can view only your own relief requests"
            )

    return relief_request


# 5. Update my relief request
@router.put(
    "/{request_id}",
    response_model=ReliefRequestResponse
)
def update_relief_request(
    request_id: int,
    payload: ReliefRequestUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("CITIZEN"))
):
    citizen = get_citizen_profile(db, current_user.id)

    relief_request = db.query(ReliefRequest).filter(
        ReliefRequest.id == request_id,
        ReliefRequest.citizen_id == citizen.id
    ).first()

    if not relief_request:
        raise HTTPException(
            status_code=404,
            detail="Relief request not found"
        )

    if relief_request.status != "PENDING":
        raise HTTPException(
            status_code=409,
            detail="Only pending relief requests can be edited"
        )

    
    update_data = payload.model_dump(
        exclude_unset=True,
        exclude_none=True
    )

    # Validate the final GPS coordinate pair
    new_latitude = update_data.get(
        "latitude", relief_request.latitude
    )
    new_longitude = update_data.get(
        "longitude", relief_request.longitude
    )

    if (new_latitude is None) != (new_longitude is None):
        raise HTTPException(
            status_code=422,
            detail="Latitude and longitude must be provided together"
        )

    # Apply validated updates
    for field, value in update_data.items():
        setattr(relief_request, field, value)

    try:
        db.commit()
        db.refresh(relief_request)
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=400,
            detail="Could not update relief request"
        )

    return relief_request



# 6. Update relief request status (Admin / Coordinator)
@router.patch(
    "/{request_id}/status",
    response_model=ReliefRequestResponse
)
def update_relief_request_status(
    request_id: int,
    payload: ReliefRequestStatusUpdate,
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

    # Protected transitions require dedicated workflows.
    protected_statuses = {
        "APPROVED",
        "ALLOCATED",
        "COMPLETED",
    }

    if payload.status.upper() in protected_statuses:
        raise HTTPException(
            status_code=409,
            detail=(
                "This status requires a verified approval "
                "or allocation workflow"
            ),
        )

    relief_request.status = payload.status

    db.commit()
    db.refresh(relief_request)

    return relief_request
    
# 7. Update relief request priority (Admin / Coordinator)
@router.patch(
    "/{request_id}/priority",
    response_model=ReliefRequestResponse
)
def update_relief_request_priority(
    request_id: int,
    payload: ReliefRequestPriorityUpdate,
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

    relief_request.priority = payload.priority

    db.commit()
    db.refresh(relief_request)

    return relief_request


# 8. Get allocations associated with a relief request
@router.get(
    "/{request_id}/allocations",
    response_model=list[AllocationResponse]
)
def get_request_allocations(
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


# 9. Delete my pending relief request
@router.delete("/{request_id}")
def delete_relief_request(
    request_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("CITIZEN"))
):
    citizen = get_citizen_profile(db, current_user.id)

    relief_request = db.query(ReliefRequest).filter(
        ReliefRequest.id == request_id,
        ReliefRequest.citizen_id == citizen.id
    ).first()

    if not relief_request:
        raise HTTPException(
            status_code=404,
            detail="Relief request not found"
        )

    if relief_request.status != "PENDING":
        raise HTTPException(
            status_code=409,
            detail="Only pending relief requests can be deleted"
        )

    existing_allocation = db.query(Allocation).filter(
        Allocation.request_id == request_id
    ).first()

    existing_approval = db.query(ApprovalRequest).filter(
        ApprovalRequest.request_id == request_id
    ).first()

    if existing_allocation or existing_approval:
        raise HTTPException(
            status_code=409,
            detail="Cannot delete a relief request that has allocations or approval records"
        )

    db.delete(relief_request)
    db.commit()

    return {"message": "Relief request deleted successfully"}


