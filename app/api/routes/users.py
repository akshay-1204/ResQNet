
from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    status,
    BackgroundTasks,
    Request,
)
from datetime import datetime, timezone
from uuid import uuid4
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from app.database.db import get_db
from app.models.models import User, Volunteer, Organization, OrganizationApplicant, Citizen, AdminMFACredential, AuthSession, OTPChallenge, ProfileVerificationEvent, AuditLog

from app.schemas.user import (
    UserCreate,
    UserLogin,
    UserUpdate,
    UserResponse,
    UserStatusUpdate,
    UserRoleUpdate, UserPreferencesUpdate, VolunteerRegistration, OrganizationRegistration
)
from app.core.security import (
    hash_password,
    verify_password,
    burn_password_check,
    decrypt_totp_secret,
    digest_secret,
    consume_recovery_code,
    matching_totp_step,
)

from app.core.dependencies import (
    get_current_user,
    require_roles
)

from app.utils.email import send_welcome_email
from app.services.auth import create_token_pair
from app.services.auth_service import enforce_rate_limit
from app.services.notification_service import create_notification
from app.services.phone_verification import phone_verification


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
    request: Request,
    db: Session = Depends(get_db)
):
    enforce_rate_limit(db, request, scope="citizen_registration", identity=str(payload.email).lower(), limit=5)
    email = str(payload.email).lower()
    phone = payload.phone.strip()
    existing_user = db.query(User).filter(
        (User.email == email) |
        (User.phone == phone)
    ).first()

    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email or phone number already exists"
        )

    user = User(
        full_name=payload.full_name,
        email=email,
        phone=phone,
        hashed_password=hash_password(payload.password),
        role="CITIZEN"
    )

    try:
        db.add(user)
        db.commit()
        db.refresh(user)

    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Email or phone number already exists") from exc

    background_tasks.add_task(
        send_welcome_email,
        user.email,
        user.full_name,
        user.role,
    )

    return user


@router.post("/register-volunteer", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
def register_volunteer(payload: VolunteerRegistration, request: Request, background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
    """Create an unverified volunteer account and profile atomically."""
    enforce_rate_limit(db, request, scope="volunteer_registration", identity=str(payload.email).lower(), limit=5)
    email = str(payload.email).lower()
    phone = payload.phone.strip()
    if db.query(User.id).filter((User.email == email) | (User.phone == phone)).first():
        raise HTTPException(status_code=409, detail="Email or phone number already exists")
    user = User(full_name=payload.full_name, email=email, phone=phone,
                hashed_password=hash_password(payload.password), role="VOLUNTEER")
    try:
        db.add(user)
        db.flush()
        db.add(Volunteer(user_id=user.id, skills=payload.skills,
                         training_details=payload.training_details,
                         certifications=payload.certifications,
                         operational_areas=payload.operational_areas,
                         verification_status="PENDING"))
        db.commit()
        db.refresh(user)
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Email or phone number already exists") from exc
    background_tasks.add_task(send_welcome_email, user.email, user.full_name, user.role)
    return user


@router.post("/register-ngo", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
@router.post("/register-organization", response_model=UserResponse, status_code=status.HTTP_201_CREATED, include_in_schema=False)
def register_organization(payload: OrganizationRegistration, request: Request, background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
    """Create a pending organization and the applicant account together."""
    enforce_rate_limit(db, request, scope="ngo_registration", identity=str(payload.email).lower(), limit=5)
    email = str(payload.email).lower()
    phone = payload.phone.strip()
    if db.query(User.id).filter((User.email == email) | (User.phone == phone)).first():
        raise HTTPException(status_code=409, detail="Email or phone number already exists")
    user = User(full_name=payload.full_name, email=email, phone=phone,
                hashed_password=hash_password(payload.password), role="ORGANIZATION")
    organization = Organization(name=payload.organization_name, address=payload.organization_address,
                                registration_number=payload.registration_number, contact_email=email,
                                contact_phone=phone, registration_authority=payload.registration_authority,
                                operational_areas=payload.operational_areas,
                                verification_status="PENDING", registration_verification_status="PENDING")
    try:
        db.add_all([user, organization])
        db.flush()
        db.add(OrganizationApplicant(user_id=user.id, organization_id=organization.id))
        db.commit()
        db.refresh(user)
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Account or organization registration already exists") from exc
    background_tasks.add_task(send_welcome_email, user.email, user.full_name, "NGO")
    return user


# 2. USER LOGIN
@router.post("/login")
def login_user(
    payload: UserLogin,
    request: Request,
    db: Session = Depends(get_db)
):
    email = str(payload.email).lower()
    enforce_rate_limit(db, request, scope="login", identity=email, limit=10, block_seconds=900)
    user = db.query(User).filter(
        User.email == email
    ).first()

    if user is None:
        burn_password_check(payload.password)
        raise HTTPException(status_code=401, detail="Incorrect email or password")
    if not verify_password(payload.password, user.hashed_password) or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password"
        )
    if user.role.upper() == "ADMIN":
        credential = db.query(AdminMFACredential).filter(
            AdminMFACredential.user_id == user.id
        ).with_for_update().first()
        if credential is None or credential.confirmed_at is None:
            raise HTTPException(status_code=403, detail="Administrator authenticator enrollment is required")
        code = payload.mfa_code or ""
        secret = decrypt_totp_secret(credential.secret_ciphertext)
        accepted_step = matching_totp_step(secret, code)
        if accepted_step is not None:
            if credential.last_totp_step is not None and accepted_step <= credential.last_totp_step:
                raise HTTPException(status_code=401, detail="Authenticator code is invalid")
            credential.last_totp_step = accepted_step
            db.commit()
        else:
            remaining = consume_recovery_code(code, credential.recovery_code_digests or [])
            if remaining is None:
                raise HTTPException(status_code=401, detail="Administrator authenticator code is required")
            credential.recovery_code_digests = remaining
            db.commit()
    return create_token_pair(db, user, admin_mfa_verified=user.role.upper() == "ADMIN")


# 3. GET ALL USERS - ADMIN ONLY
@router.get(
    "/",
    response_model=list[UserResponse]
)
def get_all_users(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("ADMIN"))
):
    users = db.query(User).order_by(User.created_at.desc()).all()
    return [_user_response_with_profile_reference(db, user) for user in users]


def _user_response_with_profile_reference(db: Session, user: User) -> dict:
    """Expose the account's existing role reference without inventing a second ID."""
    payload = UserResponse.model_validate(user).model_dump()
    proof = phone_verification(db, user)
    payload["phone_verification_status"] = proof.status
    payload["phone_verification_method"] = proof.status if proof.is_genuine else None
    payload["phone_verified"] = proof.is_genuine
    if not payload.get("public_reference_id"):
        role = user.role.upper()
        if role == "CITIZEN":
            profile = db.query(Citizen).filter(Citizen.user_id == user.id).first()
        elif role == "VOLUNTEER":
            profile = db.query(Volunteer).filter(Volunteer.user_id == user.id).first()
        elif role in {"NGO", "ORGANIZATION"}:
            applicant = db.query(OrganizationApplicant).filter(OrganizationApplicant.user_id == user.id).first()
            profile = db.get(Organization, applicant.organization_id) if applicant else None
        else:
            profile = None
        payload["public_reference_id"] = getattr(profile, "public_reference_id", None)
    return payload


# 4. GET LOGGED-IN USER PROFILE
@router.get(
    "/me",
    response_model=UserResponse
)
def get_my_profile(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    return _user_response_with_profile_reference(db, current_user)


@router.patch("/me/preferences", response_model=UserResponse)
def update_my_preferences(
    payload: UserPreferencesUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    current_user.preferences = {**(current_user.preferences or {}), "low_bandwidth_mode": payload.low_bandwidth_mode}
    db.commit()
    db.refresh(current_user)
    return _user_response_with_profile_reference(db, current_user)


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

    phone_changed = "phone" in update_data and current_user.phone != update_data["phone"].strip()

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
    if phone_changed:
        current_user.phone = update_data["phone"].strip()
        current_user.phone_verified_at = None
        db.query(OTPChallenge).filter(
            OTPChallenge.user_id == current_user.id,
            OTPChallenge.consumed_at.is_(None),
        ).update({OTPChallenge.consumed_at: datetime.now(timezone.utc)}, synchronize_session=False)
        volunteer = db.query(Volunteer).filter(Volunteer.user_id == current_user.id).with_for_update().first()
        if volunteer:
            volunteer.availability_status = "UNAVAILABLE"
            volunteer.operational_readiness_status = "NOT_READY"
            if volunteer.verification_status == "VERIFIED":
                volunteer.verification_status = "UNDER_REVIEW"
                volunteer.verified_at = None
                db.add(ProfileVerificationEvent(
                    profile_type="VOLUNTEER", profile_id=volunteer.id, actor_user_id=current_user.id,
                    from_status="VERIFIED", to_status="UNDER_REVIEW", remarks="Mobile number changed; contact review is required.",
                ))
        applicant = db.query(OrganizationApplicant).filter(OrganizationApplicant.user_id == current_user.id).first()
        organization = db.get(Organization, applicant.organization_id) if applicant else None
        if organization:
            organization.contact_phone = current_user.phone
            organization.contact_verified_at = None
            if organization.verification_status == "VERIFIED":
                organization.verification_status = "UNDER_REVIEW"
                organization.verified_at = None
                db.add(ProfileVerificationEvent(
                    profile_type="NGO", profile_id=organization.id, actor_user_id=current_user.id,
                    from_status="VERIFIED", to_status="UNDER_REVIEW", remarks="Representative mobile changed; contact review is required.",
                ))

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

    user = db.query(User).filter(User.id == user_id).with_for_update().first()

    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )

    if user.is_active == payload.is_active:
        raise HTTPException(status_code=409, detail="Account already has the requested active state")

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
    if not payload.is_active:
        db.query(AuthSession).filter(
            AuthSession.user_id == user.id,
            AuthSession.revoked_at.is_(None),
        ).update({AuthSession.revoked_at: datetime.now(timezone.utc)}, synchronize_session=False)

    db.add(AuditLog(
        user_id=current_user.id,
        action="ACCOUNT_ACTIVATED" if payload.is_active else "ACCOUNT_DEACTIVATED",
        entity_type="USER",
        entity_id=user.id,
        description=payload.remarks.strip(),
    ))
    create_notification(
        db,
        user_id=user.id,
        event_key=f"account-status:{user.id}:{uuid4().hex}",
        notification_type="ACCOUNT_STATUS",
        title="Account access updated",
        message=("Your account access was restored." if payload.is_active else "Your account access was suspended. Contact ResQNet support if you need help."),
    )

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

    user = db.query(User).filter(User.id == user_id).with_for_update().first()

    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )

    requested_role = "ORGANIZATION" if payload.role == "NGO" else payload.role
    if user.role == requested_role:
        raise HTTPException(status_code=409, detail="Account already has the requested role")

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

    previous_role = user.role
    user.role = requested_role
    db.query(AuthSession).filter(
        AuthSession.user_id == user.id,
        AuthSession.revoked_at.is_(None),
    ).update({AuthSession.revoked_at: datetime.now(timezone.utc)}, synchronize_session=False)

    db.add(AuditLog(
        user_id=current_user.id,
        action="ACCOUNT_ROLE_CHANGED",
        entity_type="USER",
        entity_id=user.id,
        description=f"Role changed from {previous_role} to {requested_role}. Reason: {payload.remarks.strip()}",
    ))
    create_notification(
        db,
        user_id=user.id,
        event_key=f"account-role:{user.id}:{uuid4().hex}",
        notification_type="ACCOUNT_ROLE",
        title="Account access updated",
        message=f"Your account access role is now {payload.role.replace('_', ' ').title()}.",
    )

    db.commit()
    db.refresh(user)

    return user
