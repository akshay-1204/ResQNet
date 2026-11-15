
from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    status
)

from sqlalchemy.orm import Session

from app.database.db import get_db
from app.models.models import Citizen, User

from app.schemas.citizen import (
    CitizenCreate,
    CitizenUpdate,
    CitizenResponse
)

from app.core.dependencies import (
    get_current_user,
    require_roles
)


router = APIRouter(
    prefix="/citizens",
    tags=["Citizens"]
)


# 1. CREATE CITIZEN PROFILE
@router.post(
    "/",
    response_model=CitizenResponse,
    status_code=status.HTTP_201_CREATED
)
def create_citizen(
    payload: CitizenCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("CITIZEN"))
):

    existing_profile = db.query(Citizen).filter(
        Citizen.user_id == current_user.id
    ).first()

    if existing_profile:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Citizen profile already exists"
        )

    citizen = Citizen(
        user_id=current_user.id,
        **payload.model_dump()
    )

    db.add(citizen)
    db.commit()
    db.refresh(citizen)

    return citizen


# 2. GET LOGGED-IN CITIZEN PROFILE
@router.get(
    "/me",
    response_model=CitizenResponse
)
def get_my_citizen_profile(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("CITIZEN"))
):

    citizen = db.query(Citizen).filter(
        Citizen.user_id == current_user.id
    ).first()

    if not citizen:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Citizen profile not found"
        )

    return citizen


# 3. UPDATE LOGGED-IN CITIZEN PROFILE
@router.put(
    "/me",
    response_model=CitizenResponse
)
def update_my_citizen_profile(
    payload: CitizenUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("CITIZEN"))
):

    citizen = db.query(Citizen).filter(
        Citizen.user_id == current_user.id
    ).first()

    if not citizen:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Citizen profile not found"
        )

    update_data = payload.model_dump(
        exclude_unset=True,
        exclude_none=True
    )

    for field, value in update_data.items():
        setattr(citizen, field, value)

    db.commit()
    db.refresh(citizen)

    return citizen


# 4. GET ALL CITIZEN PROFILES
@router.get(
    "/",
    response_model=list[CitizenResponse]
)
def get_all_citizens(
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    )
):

    return db.query(Citizen).all()


# 5. GET CITIZEN PROFILE BY ID
@router.get(
    "/{citizen_id}",
    response_model=CitizenResponse
)
def get_citizen_by_id(
    citizen_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    )
):

    citizen = db.query(Citizen).filter(
        Citizen.id == citizen_id
    ).first()

    if not citizen:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Citizen profile not found"
        )

    return citizen

