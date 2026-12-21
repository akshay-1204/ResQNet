"""Authentication lifecycle endpoints: bootstrap, MFA, recovery, refresh, logout."""
from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials
from jose import JWTError
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.dependencies import bearer_scheme, get_current_user, require_roles
from app.core.browser_auth import (
    PORTAL_ROLES,
    ROLE_COOKIES,
    clear_refresh_cookie,
    require_browser_origin,
    set_refresh_cookie,
)
from app.core.security import (
    create_token,
    decode_access_token,
    decrypt_totp_secret,
    encrypt_totp_secret,
    generate_recovery_codes,
    generate_totp_secret,
    hash_password,
    matching_totp_step,
    totp_provisioning_uri,
    purpose_secret_digest,
    purpose_secret_candidates,
    verify_purpose_secret_digest,
)
from app.database.db import get_db
from app.models.models import (
    AdminInitialization,
    AdminMFACredential,
    AuthSession,
    PasswordRecoveryToken,
    User,
)
from app.schemas.user import (
    AdminInitializationRequest,
    AdminMFAConfirmation,
    AdminRecoveryCodeReplacement,
    PasswordRecoveryConfirmation,
    PasswordRecoveryRequest,
    TokenRefreshRequest,
    UserLogin,
)
from app.services.auth import (
    create_token_pair,
    refresh_token_pair,
    refresh_token_was_rotated,
    revoke_refresh_session,
)
from app.core.security import REFRESH_TOKEN_EXPIRE_DAYS
from app.services.auth_service import enforce_rate_limit
from app.services.admin_security_service import replace_administrator_recovery_codes
from app.utils.email import send_password_recovery_email, send_welcome_email

router = APIRouter(prefix="/auth", tags=["Authentication"])
RECOVERY_RESPONSE = {"message": "If the account is eligible, recovery instructions will be sent."}


@router.get("/admin/initialization-status")
def administrator_initialization_status(request: Request, db: Session = Depends(get_db)):
    """Expose only whether the one-time administrator bootstrap is still available."""
    enforce_rate_limit(db, request, scope="admin_initialize_status", limit=30, window_seconds=3600, block_seconds=900)
    setup = db.query(AdminInitialization).filter(AdminInitialization.id == 1).first()
    admin_exists = db.query(User.id).filter(User.role == "ADMIN").first() is not None
    initialized = admin_exists or setup is None or setup.consumed_at is not None
    available = not initialized and setup.expires_at > datetime.now(timezone.utc)
    return {"initialized": bool(initialized), "setup_available": bool(available)}


def _enrollment_token(user: User) -> str:
    return create_token(
        {"sub": str(user.id), "scope": "admin_mfa_enrollment"},
        token_type="admin_enrollment",
        lifetime=timedelta(minutes=10),
    )


@router.post("/admin/initialize", status_code=status.HTTP_201_CREATED)
def initialize_first_admin(
    payload: AdminInitializationRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    enforce_rate_limit(db, request, scope="admin_initialize", limit=10, block_seconds=1800)
    try:
        db.execute(text("SELECT pg_advisory_xact_lock(728163442)"))
        setup = db.query(AdminInitialization).filter(AdminInitialization.id == 1).with_for_update().first()
        if setup is None:
            raise HTTPException(status_code=503, detail="Administrator setup has not been provisioned by an operator")
        if setup.consumed_at is not None:
            raise HTTPException(status_code=409, detail="Administrator initialization is already complete")
        if setup.expires_at <= datetime.now(timezone.utc):
            raise HTTPException(status_code=401, detail="Initialization token is invalid or expired")
        if not verify_purpose_secret_digest("admin-initialization", payload.setup_token, setup.token_hash):
            raise HTTPException(status_code=401, detail="Invalid initialization token")
        if db.query(User.id).filter(User.role == "ADMIN").first():
            setup.consumed_at = datetime.now(timezone.utc)
            db.commit()
            raise HTTPException(status_code=409, detail="Administrator initialization is already complete")

        user = User(
            full_name=payload.full_name.strip(),
            email=str(payload.email).lower(),
            phone=payload.phone.strip(),
            hashed_password=hash_password(payload.password),
            role="ADMIN",
            is_active=True,
        )
        secret = generate_totp_secret()
        db.add(user)
        db.flush()
        db.add(AdminMFACredential(user_id=user.id, secret_ciphertext=encrypt_totp_secret(secret)))
        setup.consumed_at = datetime.now(timezone.utc)
        db.commit()
        return {
            "message": "Administrator created. Complete authenticator enrollment before login.",
            "user_id": user.id,
            "public_reference_id": user.public_reference_id,
            "enrollment_token": _enrollment_token(user),
            "totp_secret": secret,
            "otpauth_uri": totp_provisioning_uri(secret, user.email),
        }
    except HTTPException:
        if db.in_transaction():
            db.rollback()
        raise
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Account email or phone already exists") from exc
    except Exception:
        db.rollback()
        raise


@router.post("/admin/mfa/confirm")
def confirm_admin_mfa(
    payload: AdminMFAConfirmation,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    enforce_rate_limit(db, request, scope="admin_mfa_enrollment", identity=payload.enrollment_token[:32], limit=8)
    try:
        claims = decode_access_token(payload.enrollment_token)
        if claims.get("token_type") != "admin_enrollment" or claims.get("scope") != "admin_mfa_enrollment":
            raise ValueError("wrong token purpose")
        user_id = int(claims["sub"])
    except (JWTError, KeyError, TypeError, ValueError) as exc:
        raise HTTPException(status_code=401, detail="Enrollment token is invalid or expired") from exc
    credential = db.query(AdminMFACredential).filter(AdminMFACredential.user_id == user_id).with_for_update().first()
    user = db.query(User).filter(User.id == user_id, User.role == "ADMIN", User.is_active.is_(True)).first()
    if credential is None or user is None or credential.confirmed_at is not None:
        raise HTTPException(status_code=409, detail="Administrator MFA enrollment is unavailable")
    secret = decrypt_totp_secret(credential.secret_ciphertext)
    accepted_step = matching_totp_step(secret, payload.code)
    if accepted_step is None:
        raise HTTPException(status_code=401, detail="Authenticator code is invalid")
    codes, digests = generate_recovery_codes()
    credential.last_totp_step = accepted_step
    credential.recovery_code_digests = digests
    credential.confirmed_at = datetime.now(timezone.utc)
    db.commit()
    background_tasks.add_task(send_welcome_email, user.email, user.full_name, "ADMIN")
    return {"message": "Administrator MFA enabled. Store the recovery codes securely; they are shown once.", "recovery_codes": codes}


@router.post("/admin/recovery-codes/replace")
def replace_admin_recovery_codes(
    payload: AdminRecoveryCodeReplacement,
    request: Request,
    current_user: User = Depends(require_roles("ADMIN")),
    db: Session = Depends(get_db),
):
    """Require the current password and an unused TOTP step to replace recovery codes."""
    enforce_rate_limit(
        db,
        request,
        scope="admin_recovery_code_replace",
        identity=str(current_user.id),
        limit=5,
        window_seconds=900,
        block_seconds=900,
    )
    if not payload.confirm_replacement:
        raise HTTPException(status_code=400, detail={"code": "ADMIN_RECOVERY_REPLACEMENT_CONFIRMATION_REQUIRED"})
    codes = replace_administrator_recovery_codes(
        db,
        current_user,
        current_password=payload.current_password.get_secret_value(),
        mfa_code=payload.mfa_code,
    )
    return {"message": "Recovery codes replaced. Save the new codes; they are shown once.", "recovery_codes": codes}


@router.post("/password-recovery", status_code=status.HTTP_202_ACCEPTED)
def request_password_recovery(
    payload: PasswordRecoveryRequest,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    email = str(payload.email).lower()
    enforce_rate_limit(db, request, scope="password_recovery", identity=email, limit=5, block_seconds=1800)
    user = db.query(User).filter(User.email == email, User.is_active.is_(True)).first()
    if user is not None:
        now = datetime.now(timezone.utc)
        db.query(PasswordRecoveryToken).filter(
            PasswordRecoveryToken.user_id == user.id,
            PasswordRecoveryToken.consumed_at.is_(None),
        ).update({PasswordRecoveryToken.consumed_at: now}, synchronize_session=False)
        raw_token = secrets.token_urlsafe(36)
        db.add(PasswordRecoveryToken(
            user_id=user.id,
            token_digest=purpose_secret_digest("password-recovery", raw_token),
            expires_at=now + timedelta(minutes=30),
        ))
        db.commit()
        background_tasks.add_task(send_password_recovery_email, user.email, raw_token)
    return RECOVERY_RESPONSE


@router.post("/password-recovery/confirm")
def confirm_password_recovery(
    payload: PasswordRecoveryConfirmation,
    request: Request,
    db: Session = Depends(get_db),
):
    enforce_rate_limit(db, request, scope="password_recovery_confirm", identity=purpose_secret_digest("password-recovery", payload.token)[:24], limit=8)
    now = datetime.now(timezone.utc)
    token = db.query(PasswordRecoveryToken).filter(
        PasswordRecoveryToken.token_digest.in_(purpose_secret_candidates("password-recovery", payload.token)),
    ).with_for_update().first()
    if token is None or token.consumed_at is not None or token.expires_at <= now:
        raise HTTPException(status_code=400, detail="Recovery token is invalid or expired")
    user = db.query(User).filter(User.id == token.user_id, User.is_active.is_(True)).with_for_update().first()
    if user is None:
        token.consumed_at = now
        db.commit()
        raise HTTPException(status_code=400, detail="Recovery token is invalid or expired")
    token.consumed_at = now
    user.hashed_password = hash_password(payload.new_password)
    db.query(AuthSession).filter(AuthSession.user_id == user.id, AuthSession.revoked_at.is_(None)).update(
        {AuthSession.revoked_at: now}, synchronize_session=False
    )
    db.commit()
    return {"message": "Password updated. Sign in with your new password."}


@router.post("/token/refresh")
def refresh_tokens(payload: TokenRefreshRequest, request: Request, db: Session = Depends(get_db)):
    enforce_rate_limit(
        db, request, scope="refresh_token",
        identity=purpose_secret_digest("auth-session", payload.refresh_token)[:32], limit=20,
    )
    return refresh_token_pair(db, payload.refresh_token)


def _browser_portal(portal: str) -> str:
    normalized = portal.lower()
    if normalized not in PORTAL_ROLES:
        raise HTTPException(status_code=404, detail="Portal is not available")
    return normalized


def _browser_session_expired(portal: str) -> JSONResponse:
    response = JSONResponse(status_code=401, content={"detail": "Browser session is invalid or expired"})
    clear_refresh_cookie(response, portal)
    return response


@router.post("/browser/{portal}/login")
def browser_login(
    portal: str,
    payload: UserLogin,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    """Authenticate a browser component without exposing refresh tokens."""
    portal = _browser_portal(portal)
    require_browser_origin(request)
    # Reuse the established password, rate-limit and Administrator MFA path.
    from app.api.routes.users import login_user

    pair = login_user(payload, request, db)
    actual_role = pair.get("role", "").upper()
    if actual_role != PORTAL_ROLES[portal]:
        revoke_refresh_session(db, pair["refresh_token"])
        raise HTTPException(status_code=403, detail="Choose the portal assigned to this account")
    set_refresh_cookie(response, portal, pair["refresh_token"], REFRESH_TOKEN_EXPIRE_DAYS * 86400)
    return {
        "access_token": pair["access_token"],
        "token_type": pair["token_type"],
        "expires_in": pair["expires_in"],
        "role": actual_role,
    }


@router.post("/browser/{portal}/refresh")
def browser_refresh(
    portal: str,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    portal = _browser_portal(portal)
    require_browser_origin(request)
    raw_token = request.cookies.get(ROLE_COOKIES[portal])
    if not raw_token:
        return _browser_session_expired(portal)
    enforce_rate_limit(
        db,
        request,
        scope="refresh_token",
        identity=purpose_secret_digest("auth-session", raw_token)[:32],
        limit=20,
    )
    try:
        pair = refresh_token_pair(db, raw_token)
    except HTTPException as exc:
        if exc.status_code != 401:
            raise
        if refresh_token_was_rotated(db, raw_token):
            # Another tab already rotated this still-valid session. Do not
            # clear the shared cookie: the winning response may have installed
            # the current token, or may still be in flight.
            return JSONResponse(status_code=409, content={"detail": "Browser session refresh is already in progress"})
        return _browser_session_expired(portal)
    actual_role = pair.get("role", "").upper()
    if actual_role != PORTAL_ROLES[portal]:
        return _browser_session_expired(portal)
    # Rotation and all session/MFA checks remain in the existing service.
    set_refresh_cookie(response, portal, pair["refresh_token"], REFRESH_TOKEN_EXPIRE_DAYS * 86400)
    return {
        "access_token": pair["access_token"],
        "token_type": pair["token_type"],
        "expires_in": pair["expires_in"],
        "role": actual_role,
    }


@router.post("/browser/{portal}/logout", status_code=status.HTTP_204_NO_CONTENT)
def browser_logout(
    portal: str,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    portal = _browser_portal(portal)
    require_browser_origin(request)
    raw_token = request.cookies.get(ROLE_COOKIES[portal])
    if raw_token:
        revoke_refresh_session(db, raw_token)
    clear_refresh_cookie(response, portal)
    response.status_code = status.HTTP_204_NO_CONTENT
    return response


@router.post("/logout")
def logout(
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    del current_user
    try:
        claims = decode_access_token(credentials.credentials) if credentials else {}
        session_id = claims.get("sid")
    except JWTError:
        session_id = None
    if session_id is not None:
        session = db.query(AuthSession).filter(AuthSession.id == int(session_id)).with_for_update().first()
        if session is not None and session.revoked_at is None:
            session.revoked_at = datetime.now(timezone.utc)
            db.commit()
    return {"message": "Signed out"}
