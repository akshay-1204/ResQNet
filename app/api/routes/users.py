
from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    status,
    BackgroundTasks
)
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from app.database.db import get_db
from app.models.models import User, Volunteer, Organization, OrganizationApplicant

from app.schemas.user import (
    UserCreate,
    UserLogin,
    UserUpdate,
    UserResponse,
    UserStatusUpdate,
    UserRoleUpdate, VolunteerRegistration, OrganizationRegistration
)
from app.core.security import (
    hash_password,
    verify_password,
    create_access_token
)

from app.core.dependencies import (
    get_current_user,
    require_roles
)

from app.utils.email import send_welcome_email


router = APIRouter(
    prefix="/users",
    tags=["Users"]
)


# 1. CREATE USER / REGISTER
@router.post(
    "/",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED
)
def create_user(
    payload: UserCreate,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db)
):
    existing_user = db.query(User).filter(
        (User.email == payload.email) |
        (User.phone == payload.phone)
    ).first()

    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email or phone number already exists"
        )

    user = User(
        full_name=payload.full_name,
        email=payload.email,
        phone=payload.phone,
        hashed_password=hash_password(payload.password),
        role="CITIZEN"
    )

    try:
        db.add(user)
        db.commit()
        db.refresh(user)

    except Exception:
        db.rollback()
        raise

    background_tasks.add_task(
        send_welcome_email,
        user.email,
        user.full_name
    )

    return user


@router.post("/register-volunteer", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
def register_volunteer(payload: VolunteerRegistration, db: Session = Depends(get_db)):
    """Create an unverified volunteer account and profile atomically."""
    if db.query(User.id).filter((User.email == payload.email) | (User.phone == payload.phone)).first():
        raise HTTPException(status_code=409, detail="Email or phone number already exists")
    user = User(full_name=payload.full_name, email=payload.email, phone=payload.phone,
                hashed_password=hash_password(payload.password), role="VOLUNTEER")
    try:
        db.add(user)
        db.flush()
        db.add(Volunteer(user_id=user.id, skills=payload.skills,
                         training_details=payload.training_details, verification_status="PENDING"))
        db.commit()
        db.refresh(user)
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Email or phone number already exists") from exc
    return user


@router.post("/register-organization", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
def register_organization(payload: OrganizationRegistration, db: Session = Depends(get_db)):
    """Create a pending organization and the applicant account together."""
    if db.query(User.id).filter((User.email == payload.email) | (User.phone == payload.phone)).first():
        raise HTTPException(status_code=409, detail="Email or phone number already exists")
    user = User(full_name=payload.full_name, email=payload.email, phone=payload.phone,
                hashed_password=hash_password(payload.password), role="ORGANIZATION")
    organization = Organization(name=payload.organization_name, address=payload.organization_address,
                                registration_number=payload.registration_number, contact_email=payload.email,
                                contact_phone=payload.phone, verification_status="PENDING")
    try:
        db.add_all([user, organization])
        db.flush()
        db.add(OrganizationApplicant(user_id=user.id, organization_id=organization.id))
        db.commit()
        db.refresh(user)
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Account or organization registration already exists") from exc
    return user


# 2. USER LOGIN
@router.post("/login")
def login_user(
    payload: UserLogin,
    db: Session = Depends(get_db)
):
    user = db.query(User).filter(
        User.email == payload.email
    ).first()

    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password"
        )

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is inactive"
        )

    if not verify_password(
        payload.password,
        user.hashed_password
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password"
        )

    access_token = create_access_token({
        "id": user.id,
        "email": user.email,
        "role": user.role
    })

    return {
        "access_token": access_token,
        "token_type": "bearer",
        "user_id": user.id,
        "role": user.role
    }


# 3. GET ALL USERS - ADMIN ONLY
@router.get(
    "/",
    response_model=list[UserResponse]
)
def get_all_users(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("ADMIN"))
):
    return db.query(User).all()


# 4. GET LOGGED-IN USER PROFILE
@router.get(
    "/me",
    response_model=UserResponse
)
def get_my_profile(
    current_user: User = Depends(get_current_user)
):
    return current_user


# 5. UPDATE LOGGED-IN USER PROFILE
@router.put(
    "/me",
    response_model=UserResponse
)
def update_my_profile(
    payload: UserUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    update_data = payload.model_dump(
        exclude_unset=True,
        exclude_none=True
    )

    if not update_data:
        return current_user

    if "phone" in update_data:
        existing_phone = db.query(User).filter(
            User.phone == update_data["phone"],
            User.id != current_user.id
        ).first()

        if existing_phone:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Phone number already exists"
            )

    for field, value in update_data.items():
        setattr(current_user, field, value)

    try:
        db.commit()
        db.refresh(current_user)

    except Exception:
        db.rollback()
        raise

    return current_user


# 6. UPDATE USER STATUS - ADMIN ONLY

@router.patch(
    "/{user_id}/status",
    response_model=UserResponse
)
def update_user_status(
    user_id: int,
    payload: UserStatusUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("ADMIN"))
):

    user = db.query(User).filter(
        User.id == user_id
    ).first()

    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )

    if user.id == current_user.id and not payload.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You cannot deactivate your own account"
        )

    if user.role == "ADMIN" and not payload.is_active:
        active_admins = db.query(User).filter(
            User.role == "ADMIN",
            User.is_active == True
        ).count()

        if active_admins <= 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot deactivate the last active administrator"
            )

    user.is_active = payload.is_active

    db.commit()
    db.refresh(user)

    return user

# 7. UPDATE USER ROLE - ADMIN ONLY

@router.patch(
    "/{user_id}/role",
    response_model=UserResponse
)
def update_user_role(
    user_id: int,
    payload: UserRoleUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("ADMIN"))
):

    user = db.query(User).filter(
        User.id == user_id
    ).first()

    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )

    if user.id == current_user.id and payload.role != "ADMIN":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You cannot remove your own administrator role"
        )

    if user.role == "ADMIN" and payload.role != "ADMIN":
        active_admins = db.query(User).filter(
            User.role == "ADMIN",
            User.is_active == True
        ).count()

        if active_admins <= 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot remove the last active administrator"
            )

    user.role = payload.role

    db.commit()
    db.refresh(user)

    return user