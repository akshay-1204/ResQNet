
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from app.database.db import get_db
from app.models.models import Shelter, Allocation, User
from app.schemas.shelter import (
    ShelterCreate,
    ShelterUpdate,
    ShelterResponse
)
from app.core.dependencies import require_roles

router = APIRouter(
    prefix="/shelters",
    tags=["Shelters"]
)


# 1. Create a shelter
@router.post(
    "/",
    response_model=ShelterResponse,
    status_code=status.HTTP_201_CREATED
)
def create_shelter(
    payload: ShelterCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "SHELTER_MANAGER")
    )
):
    shelter_data = payload.model_dump()

    # A shelter manager can register only themselves as manager.
    if current_user.role.upper() == "SHELTER_MANAGER":
        shelter_data["manager_id"] = current_user.id
        shelter_data["organization_id"] = None
        shelter_data["operationally_suitable"] = False
        shelter_data["operational_status"] = "PENDING_REVIEW"

    shelter = Shelter(**shelter_data)

    db.add(shelter)
    db.commit()
    db.refresh(shelter)

    return shelter


# 2. Get all shelters
@router.get(
    "/",
    response_model=list[ShelterResponse]
)
def get_all_shelters(
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles(
            "ADMIN", "RELIEF_COORDINATOR", "SHELTER_MANAGER",
            "CITIZEN", "VOLUNTEER", "ORGANIZATION"
        )
    )
):
    return db.query(Shelter).all()


# 3. Get available shelters
@router.get(
    "/available",
    response_model=list[ShelterResponse]
)
def get_available_shelters(
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles(
            "ADMIN", "RELIEF_COORDINATOR", "SHELTER_MANAGER",
            "CITIZEN", "VOLUNTEER", "ORGANIZATION"
        )
    )
):
    return db.query(Shelter).filter(
        Shelter.status == "ACTIVE",
        Shelter.operational_status == "OPERATIONAL",
        Shelter.operationally_suitable.is_(True),
        Shelter.current_occupancy + Shelter.reserved_occupancy < Shelter.total_capacity
    ).all()


# 4. Get shelter by ID
@router.get(
    "/{shelter_id}",
    response_model=ShelterResponse
)
def get_shelter_by_id(
    shelter_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles(
            "ADMIN", "RELIEF_COORDINATOR", "SHELTER_MANAGER",
            "CITIZEN", "VOLUNTEER", "ORGANIZATION"
        )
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

    return shelter


# 5. Update shelter details (Admin only)
@router.put(
    "/{shelter_id}",
    response_model=ShelterResponse
)
def update_shelter(
    shelter_id: int,
    payload: ShelterUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("ADMIN"))
):
    shelter = db.query(Shelter).filter(
        Shelter.id == shelter_id
    ).first()

    if not shelter:
        raise HTTPException(
            status_code=404,
            detail="Shelter not found"
        )

    update_data = payload.model_dump(
        exclude_unset=True,
        exclude_none=True
    )

    # Validate the final capacity and occupancy together.
    new_capacity = update_data.get(
        "total_capacity", shelter.total_capacity
    )
    new_occupancy = update_data.get(
        "current_occupancy", shelter.current_occupancy
    )

    new_reserved = shelter.reserved_occupancy
    if new_occupancy + new_reserved > new_capacity:
        raise HTTPException(
            status_code=400,
            detail="Occupancy plus reserved spaces cannot exceed total capacity"
        )
    if "operationally_suitable" in update_data and current_user.role.upper() != "ADMIN":
        raise HTTPException(status_code=403, detail="Only administrators can confirm operational suitability")

    # Validate the final GPS coordinate pair.
    new_latitude = update_data.get(
        "latitude", shelter.latitude
    )
    new_longitude = update_data.get(
        "longitude", shelter.longitude
    )

    if (new_latitude is None) != (new_longitude is None):
        raise HTTPException(
            status_code=422,
            detail="Latitude and longitude must be provided together"
        )


    for field, value in update_data.items():
        setattr(shelter, field, value)

    db.commit()
    db.refresh(shelter)

    return shelter


# 6. Update shelter occupancy
@router.patch(
    "/{shelter_id}/occupancy",
    response_model=ShelterResponse
)
def update_shelter_occupancy(
    shelter_id: int,
    payload: ShelterUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "SHELTER_MANAGER")
    )
):
    if payload.current_occupancy is None:
        raise HTTPException(
            status_code=400,
            detail="current_occupancy is required"
        )

    shelter = db.query(Shelter).filter(
        Shelter.id == shelter_id
    ).first()

    if not shelter:
        raise HTTPException(
            status_code=404,
            detail="Shelter not found"
        )

    if (
        current_user.role.upper() == "SHELTER_MANAGER"
        and shelter.manager_id != current_user.id
    ):
        raise HTTPException(
            status_code=403,
            detail="You can update only your own shelter's occupancy"
        )

    if payload.current_occupancy > shelter.total_capacity:
        raise HTTPException(
            status_code=400,
            detail="Current occupancy cannot exceed total capacity"
        )

    shelter.current_occupancy = payload.current_occupancy

    # Keep FULL/ACTIVE status consistent with occupancy.
    if shelter.current_occupancy >= shelter.total_capacity:
        shelter.status = "FULL"
    elif shelter.status == "FULL":
        shelter.status = "ACTIVE"

    db.commit()
    db.refresh(shelter)

    return shelter


# 7. Update shelter status
@router.patch(
    "/{shelter_id}/status",
    response_model=ShelterResponse
)
def update_shelter_status(
    shelter_id: int,
    payload: ShelterUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("ADMIN"))
):
    if payload.status is None:
        raise HTTPException(
            status_code=400,
            detail="status is required"
        )

    shelter = db.query(Shelter).filter(
        Shelter.id == shelter_id
    ).first()

    if not shelter:
        raise HTTPException(
            status_code=404,
            detail="Shelter not found"
        )

    # Do not mark an occupied shelter as FULL/INACTIVE/CLOSED
    # without checking the actual capacity.
    if (
        payload.status == "ACTIVE"
        and shelter.current_occupancy >= shelter.total_capacity
    ):
        raise HTTPException(
            status_code=400,
            detail="A shelter at full capacity cannot be marked ACTIVE"
        )

    shelter.status = payload.status

    db.commit()
    db.refresh(shelter)

    return shelter


# 8. Delete shelter (Admin only)
@router.delete("/{shelter_id}")
def delete_shelter(
    shelter_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("ADMIN"))
):
    shelter = db.query(Shelter).filter(
        Shelter.id == shelter_id
    ).first()

    if not shelter:
        raise HTTPException(
            status_code=404,
            detail="Shelter not found"
        )

    existing_allocation = db.query(Allocation).filter(
        Allocation.shelter_id == shelter_id
    ).first()

    if existing_allocation:
        raise HTTPException(
            status_code=409,
            detail="Cannot delete a shelter with existing allocations"
        )

    db.delete(shelter)

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Shelter cannot be deleted because it is referenced by another record"
        )

    return {"message": "Shelter deleted successfully"}
