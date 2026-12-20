"""Transactional authentication services shared by HTTP routes."""
from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, Request, status
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.security import purpose_secret_digest
from app.models.models import AuthRateLimit


def enforce_rate_limit(
    db: Session,
    request: Request,
    *,
    scope: str,
    identity: str = "",
    limit: int = 10,
    window_seconds: int = 900,
    block_seconds: int = 900,
) -> None:
    """Atomically enforce a shared PostgreSQL fixed-window limit."""
    address = request.client.host if request.client else "unknown"
    bucket_hash = hashlib.sha256(f"{scope}:{address}:{identity.casefold()}".encode()).hexdigest()
    lock_id = int(bucket_hash[:16], 16)
    if lock_id >= 2**63:
        lock_id -= 2**64
    now = datetime.now(timezone.utc)
    try:
        db.execute(text("SELECT pg_advisory_xact_lock(:lock_id)"), {"lock_id": lock_id})
        bucket = db.query(AuthRateLimit).filter(AuthRateLimit.bucket_hash == bucket_hash).with_for_update().first()
        if bucket is None:
            bucket = AuthRateLimit(bucket_hash=bucket_hash, attempts=1, window_started_at=now)
            db.add(bucket)
        elif bucket.blocked_until and bucket.blocked_until > now:
            db.commit()
            raise HTTPException(status_code=429, detail="Too many attempts. Try again later.", headers={"Retry-After": str(max(1, int((bucket.blocked_until - now).total_seconds())))})
        elif bucket.window_started_at + timedelta(seconds=window_seconds) <= now:
            bucket.window_started_at = now
            bucket.attempts = 1
            bucket.blocked_until = None
        else:
            bucket.attempts += 1
            if bucket.attempts > limit:
                bucket.blocked_until = now + timedelta(seconds=block_seconds)
        bucket.updated_at = now
        # Keep attacker-controlled address buckets bounded over time.
        db.query(AuthRateLimit).filter(AuthRateLimit.updated_at < now - timedelta(days=7)).delete(synchronize_session=False)
        blocked_until = bucket.blocked_until
        db.commit()
    except HTTPException:
        raise
    except Exception:
        db.rollback()
        raise
    if blocked_until and blocked_until > now:
        raise HTTPException(status_code=429, detail="Too many attempts. Try again later.", headers={"Retry-After": str(max(1, int((blocked_until - now).total_seconds())))})


def create_recovery_digest(raw_token: str) -> str:
    return purpose_secret_digest("password-recovery", raw_token)
