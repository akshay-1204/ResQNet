
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from app.database.db import get_db
from app.models.models import Allocation, Volunteer, User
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
        organization_id=payload.organization_id,
        skills=payload.skills,
        training_details=payload.training_details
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
    return db.query(Volunteer).all()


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

    return volunteer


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
    ).first()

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

    for field, value in update_data.items():
        setattr(volunteer, field, value)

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

    active_assignment = db.query(Allocation.id).filter(
        Allocation.volunteer_id == volunteer.id,
        Allocation.status.in_(["APPROVED", "IN_PROGRESS"]),
    ).first()
    if active_assignment and payload.availability_status != "ON_DUTY":
        raise HTTPException(status_code=409, detail="Availability cannot change while assigned to an active allocation")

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

    volunteer.verification_status = payload.verification_status

    db.commit()
    db.refresh(volunteer)

    return volunteer
