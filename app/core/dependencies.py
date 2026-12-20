from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.orm import Session
from jose import JWTError

from app.database.db import get_db
from app.models.models import User
from app.models.models import AdminMFACredential, AuthSession
from app.core.security import decode_access_token
from datetime import datetime, timezone


bearer_scheme = HTTPBearer(auto_error=False)


def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
    db: Session = Depends(get_db)
):
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Token is invalid or expired",
        headers={"WWW-Authenticate": "Bearer"}
    )

    if credentials is None:
        raise credentials_exception

    try:
        payload = decode_access_token(credentials.credentials)
        if payload.get("token_type") != "access":
            raise credentials_exception
        user_id = payload.get("sub", payload.get("id"))

        if user_id is None:
            raise credentials_exception
        user_id = int(user_id)
        session_id = payload.get("sid")
        if session_id is None:
            raise credentials_exception
        auth_session = db.query(AuthSession).filter(AuthSession.id == int(session_id)).first()
        if (
            auth_session is None
            or auth_session.user_id != user_id
            or auth_session.revoked_at is not None
            or auth_session.expires_at <= datetime.now(timezone.utc)
        ):
            raise credentials_exception

    except (JWTError, TypeError, ValueError):
        raise credentials_exception

    user = db.query(User).filter(User.id == user_id).first()

    if user is None or not user.is_active:
        raise credentials_exception
    if user.role.upper() == "ADMIN":
        if "mfa" not in payload.get("amr", []):
            raise credentials_exception
        mfa = db.query(AdminMFACredential).filter(AdminMFACredential.user_id == user.id).first()
        if mfa is None or mfa.confirmed_at is None:
            raise credentials_exception

    return user

# ROLE-BASED ACCESS CONTROL

def require_roles(*allowed_roles: str):
    role_aliases = {"NGO": "ORGANIZATION", "ORGANIZATION": "ORGANIZATION"}
    allowed = {role_aliases.get(role.upper(), role.upper()) for role in allowed_roles}

    def role_checker(
        current_user: User = Depends(get_current_user)
    ):

        actual_role = role_aliases.get(current_user.role.upper(), current_user.role.upper())
        if actual_role not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to perform this action"
            )

        return current_user

    return role_checker
