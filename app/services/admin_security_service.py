"""Transactional administrator security operations."""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.security import (
    RECOVERY_CODE_HMAC_KEY,
    decrypt_totp_secret,
    generate_recovery_codes,
    matching_totp_step,
    verify_password,
)
from app.models.models import AdminMFACredential, AuditLog, User


def _replacement_lock_id(user_id: int) -> int:
    raw = hashlib.sha256(f"resqnet/admin-recovery-replacement/v1:{user_id}".encode("ascii")).digest()[:8]
    value = int.from_bytes(raw, "big", signed=False)
    return value - 2**64 if value >= 2**63 else value


def replace_administrator_recovery_codes(
    db: Session,
    administrator: User,
    *,
    current_password: str,
    mfa_code: str,
) -> list[str]:
    """Atomically replace codes after password + fresh, unused TOTP verification.

    The returned plaintext codes exist only in this response. The database gets
    versioned HMAC digests; no prior digest remains after the transaction.
    """
    if not RECOVERY_CODE_HMAC_KEY:
        raise HTTPException(status_code=503, detail={"code": "ADMIN_SECURITY_CONFIGURATION_UNAVAILABLE"})

    try:
        locked = db.execute(
            text("SELECT pg_try_advisory_xact_lock(:lock_id)"),
            {"lock_id": _replacement_lock_id(administrator.id)},
        ).scalar_one()
        if not locked:
            db.rollback()
            raise HTTPException(status_code=409, detail={"code": "ADMIN_RECOVERY_REPLACEMENT_IN_PROGRESS"})

        credential = (
            db.query(AdminMFACredential)
            .filter(AdminMFACredential.user_id == administrator.id)
            .with_for_update()
            .first()
        )
        if (
            credential is None
            or credential.confirmed_at is None
            or not verify_password(current_password, administrator.hashed_password)
        ):
            db.rollback()
            raise HTTPException(status_code=401, detail={"code": "ADMIN_REAUTH_REQUIRED"})

        secret = decrypt_totp_secret(credential.secret_ciphertext)
        accepted_step = matching_totp_step(secret, mfa_code)
        if accepted_step is None or (
            credential.last_totp_step is not None and accepted_step <= credential.last_totp_step
        ):
            db.rollback()
            raise HTTPException(status_code=401, detail={"code": "ADMIN_REAUTH_REQUIRED"})

        codes, digests = generate_recovery_codes()
        if not codes or len(codes) != len(digests) or any(not digest.startswith("v2$") for digest in digests):
            db.rollback()
            raise HTTPException(status_code=503, detail={"code": "ADMIN_SECURITY_CONFIGURATION_UNAVAILABLE"})

        credential.recovery_code_digests = digests
        credential.last_totp_step = accepted_step
        credential.updated_at = datetime.now(timezone.utc)
        db.add(AuditLog(
            user_id=administrator.id,
            action="ADMIN_RECOVERY_CODES_REPLACED",
            entity_type="ADMIN_MFA_CREDENTIAL",
            entity_id=administrator.id,
            description="Administrator recovery codes replaced after password and MFA re-verification.",
        ))
        db.commit()
        return codes
    except HTTPException:
        raise
    except Exception:
        db.rollback()
        raise
