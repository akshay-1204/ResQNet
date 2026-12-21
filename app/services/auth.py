"""Persistence-aware token/session helpers."""
from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from jose import JWTError
from sqlalchemy.orm import Session

from app.core.security import (
    ACCESS_TOKEN_EXPIRE_MINUTES,
    REFRESH_TOKEN_EXPIRE_DAYS,
    create_token,
    decode_access_token,
    purpose_secret_digest,
    verify_purpose_secret_digest,
)
from app.models.models import AuthSession, User
from app.models.models import AdminMFACredential


def create_token_pair(db: Session, user: User, *, admin_mfa_verified: bool = False) -> dict:
    is_admin = user.role.upper() == "ADMIN"
    if is_admin and not admin_mfa_verified:
        raise ValueError("Administrator token issuance requires completed MFA")
    now = datetime.now(timezone.utc)
    refresh_expiry = now + timedelta(days=REFRESH_TOKEN_EXPIRE_DAYS)
    session = AuthSession(
        user_id=user.id,
        token_digest=purpose_secret_digest("auth-session", secrets.token_urlsafe(48)),
        expires_at=refresh_expiry,
    )
    try:
        db.add(session)
        db.flush()
        common = {
            "sub": str(user.id), "id": user.id, "sid": session.id,
            "amr": ["pwd", "mfa"] if is_admin else ["pwd"],
        }
        access = create_token(common, token_type="access", lifetime=timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES))
        refresh = create_token(common, token_type="refresh", lifetime=timedelta(days=REFRESH_TOKEN_EXPIRE_DAYS))
        session.token_digest = purpose_secret_digest("auth-session", refresh)
        db.commit()
        return {
            "access_token": access,
            "refresh_token": refresh,
            "token_type": "bearer",
            "expires_in": ACCESS_TOKEN_EXPIRE_MINUTES * 60,
            "user_id": user.id,
            "role": "NGO" if user.role.upper() == "ORGANIZATION" else user.role.upper(),
        }
    except Exception:
        db.rollback()
        raise


def refresh_token_pair(db: Session, raw_token: str) -> dict:
    invalid = HTTPException(status_code=401, detail="Refresh token is invalid or expired")
    try:
        claims = decode_access_token(raw_token)
        if claims.get("token_type") != "refresh":
            raise invalid
        session_id = int(claims.get("sid"))
        user_id = int(claims.get("sub"))
    except (JWTError, TypeError, ValueError):
        raise invalid
    now = datetime.now(timezone.utc)
    session = db.query(AuthSession).filter(AuthSession.id == session_id).with_for_update().first()
    if (
        session is None
        or session.user_id != user_id
        or session.revoked_at is not None
        or session.expires_at <= now
        or not verify_purpose_secret_digest("auth-session", raw_token, session.token_digest)
    ):
        raise invalid
    user = db.query(User).filter(User.id == user_id, User.is_active.is_(True)).first()
    if user is None:
        session.revoked_at = now
        db.commit()
        raise invalid
    is_admin = user.role.upper() == "ADMIN"
    if is_admin:
        credential = db.query(AdminMFACredential).filter(AdminMFACredential.user_id == user.id).first()
        if "mfa" not in claims.get("amr", []) or credential is None or credential.confirmed_at is None:
            session.revoked_at = now
            db.commit()
            raise invalid
    session.expires_at = now + timedelta(days=REFRESH_TOKEN_EXPIRE_DAYS)
    common = {
        "sub": str(user.id), "id": user.id, "sid": session.id,
        "amr": claims.get("amr", ["pwd"]),
    }
    access = create_token(common, token_type="access", lifetime=timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES))
    refresh = create_token(common, token_type="refresh", lifetime=timedelta(days=REFRESH_TOKEN_EXPIRE_DAYS))
    session.token_digest = purpose_secret_digest("auth-session", refresh)
    db.commit()
    return {
        "access_token": access,
        "refresh_token": refresh,
        "token_type": "bearer",
        "expires_in": ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        "user_id": user.id,
        "role": "NGO" if user.role.upper() == "ORGANIZATION" else user.role.upper(),
    }


def revoke_refresh_session(db: Session, raw_token: str) -> bool:
    """Revoke the session represented by a valid refresh token, if present.

    Logout accepts a correctly signed refresh token for the same user/session
    even when a concurrent refresh has already rotated its digest. This lets
    logout revoke the session after a refresh race. Invalid, expired, revoked,
    or user/session-mismatched tokens remain no-ops.
    """
    try:
        claims = decode_access_token(raw_token)
        if claims.get("token_type") != "refresh":
            return False
        session_id = int(claims.get("sid"))
        user_id = int(claims.get("sub"))
    except (JWTError, TypeError, ValueError):
        return False

    session = db.query(AuthSession).filter(AuthSession.id == session_id).with_for_update().first()
    if (
        session is None
        or session.user_id != user_id
        or session.revoked_at is not None
        or session.expires_at <= datetime.now(timezone.utc)
    ):
        return False
    session.revoked_at = datetime.now(timezone.utc)
    db.commit()
    return True


def refresh_token_was_rotated(db: Session, raw_token: str) -> bool:
    """Recognize a valid prior refresh token without accepting it for refresh.

    A stale but correctly signed token can occur when multiple tabs refresh at
    once. This classification lets the browser retry without clearing a newer
    cookie set by the winning request. It never authorizes session renewal.
    """
    try:
        claims = decode_access_token(raw_token)
        if claims.get("token_type") != "refresh":
            return False
        session_id = int(claims.get("sid"))
        user_id = int(claims.get("sub"))
    except (JWTError, TypeError, ValueError):
        return False

    session = db.query(AuthSession).filter(AuthSession.id == session_id).with_for_update().first()
    return bool(
        session is not None
        and session.user_id == user_id
        and session.revoked_at is None
        and session.expires_at > datetime.now(timezone.utc)
        and not verify_purpose_secret_digest("auth-session", raw_token, session.token_digest)
    )
