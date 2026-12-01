
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from app.database.db import get_db
from app.models.models import DisasterEvent, ReliefRequest, User
from app.schemas.disaster import (
    DisasterCreate,
    DisasterUpdate,
    DisasterResponse
)
from app.core.dependencies import require_roles

router = APIRouter(
    prefix="/disasters",
    tags=["Disaster Events"]
)


# 1. Create a disaster event
@router.post(
    "/",
    response_model=DisasterResponse,
    status_code=status.HTTP_201_CREATED
)
def create_disaster(
    payload: DisasterCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    )
):
    disaster = DisasterEvent(**payload.model_dump())

    db.add(disaster)
    db.commit()
    db.refresh(disaster)

    return disaster


# 2. Get all disaster events
@router.get(
    "/",
    response_model=list[DisasterResponse]
)
def get_all_disasters(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(
        "ADMIN", "RELIEF_COORDINATOR", "VOLUNTEER",
        "ORGANIZATION", "CITIZEN", "SHELTER_MANAGER"
    ))
):
    return db.query(DisasterEvent).order_by(
        DisasterEvent.created_at.desc()
    ).all()


# 3. Get disaster by ID
@router.get(
    "/{disaster_id}",
    response_model=DisasterResponse
)
def get_disaster_by_id(
    disaster_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(
        "ADMIN", "RELIEF_COORDINATOR", "VOLUNTEER",
        "ORGANIZATION", "CITIZEN", "SHELTER_MANAGER"
    ))
):
    disaster = db.query(DisasterEvent).filter(
        DisasterEvent.id == disaster_id
    ).first()

    if not disaster:
        raise HTTPException(
            status_code=404,
            detail="Disaster event not found"
        )

    return disaster


# 4. Update disaster details (Admin / Relief Coordinator)
@router.put(
    "/{disaster_id}",
    response_model=DisasterResponse
)
def update_disaster(
    disaster_id: int,
    payload: DisasterUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    )
):
    disaster = db.query(DisasterEvent).filter(
        DisasterEvent.id == disaster_id
    ).first()

    if not disaster:
        raise HTTPException(
            status_code=404,
            detail="Disaster event not found"
        )

    update_data = payload.model_dump(
        exclude_unset=True,
        exclude_none=True
    )

    # Partial updates must not leave an invalid half-coordinate pair.
    new_latitude = update_data.get("latitude", disaster.latitude)
    new_longitude = update_data.get("longitude", disaster.longitude)
    if (new_latitude is None) != (new_longitude is None):
        raise HTTPException(
            status_code=422,
            detail="Latitude and longitude must be provided together",
        )

    for field, value in update_data.items():
        setattr(disaster, field, value)

    db.commit()
    db.refresh(disaster)

    return disaster


# 5. Update disaster status
@router.patch(
    "/{disaster_id}/status",
    response_model=DisasterResponse
)
def update_disaster_status(
    disaster_id: int,
    payload: DisasterUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    )
):
    if payload.status is None:
        raise HTTPException(
            status_code=400,
            detail="status is required"
        )

    disaster = db.query(DisasterEvent).filter(
        DisasterEvent.id == disaster_id
    ).first()

    if not disaster:
        raise HTTPException(
            status_code=404,
            detail="Disaster event not found"
        )

    disaster.status = payload.status

    db.commit()
    db.refresh(disaster)

    return disaster


# 6. Update disaster severity
@router.patch(
    "/{disaster_id}/severity",
    response_model=DisasterResponse
)
def update_disaster_severity(
    disaster_id: int,
    payload: DisasterUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    )
):
    if payload.severity is None:
        raise HTTPException(
            status_code=400,
            detail="severity is required"
        )

    disaster = db.query(DisasterEvent).filter(
        DisasterEvent.id == disaster_id
    ).first()

    if not disaster:
        raise HTTPException(
            status_code=404,
            detail="Disaster event not found"
        )

    disaster.severity = payload.severity

    db.commit()
    db.refresh(disaster)

    return disaster


# 7. Get all relief requests for a disaster
@router.get(
    "/{disaster_id}/requests"
)
def get_disaster_relief_requests(
    disaster_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    )
):
    disaster = db.query(DisasterEvent).filter(
        DisasterEvent.id == disaster_id
    ).first()

    if not disaster:
        raise HTTPException(
            status_code=404,
            detail="Disaster event not found"
        )

    requests = db.query(ReliefRequest).filter(
        ReliefRequest.disaster_id == disaster_id
    ).all()

    return requests


# 8. Delete a disaster event (Admin only)
@router.delete("/{disaster_id}")
def delete_disaster(
    disaster_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("ADMIN"))
):
    disaster = db.query(DisasterEvent).filter(
        DisasterEvent.id == disaster_id
    ).first()

    if not disaster:
        raise HTTPException(
            status_code=404,
            detail="Disaster event not found"
        )

    # Preserve disaster history if relief requests reference it.
    existing_requests = db.query(ReliefRequest).filter(
        ReliefRequest.disaster_id == disaster_id
    ).first()

    if existing_requests:
        raise HTTPException(
            status_code=409,
            detail="Cannot delete a disaster event with existing relief requests"
        )

    db.delete(disaster)

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Disaster event cannot be deleted because it is referenced by another record"
        )

    return {"message": "Disaster event deleted successfully"}
