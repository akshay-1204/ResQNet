"""Privacy controls and state transitions for verification workflows."""
from __future__ import annotations

import hashlib
import hmac
import re
import time
from datetime import datetime, timezone


class InvalidWebhook(ValueError):
    pass


IDENTITY_TRANSITIONS = {
    "PENDING": {"UNDER_REVIEW", "ON_HOLD", "REJECTED"},
    "UNDER_REVIEW": {"ON_HOLD", "VERIFIED", "REJECTED", "SUSPENDED"},
    "ON_HOLD": {"UNDER_REVIEW", "REJECTED", "SUSPENDED"},
    "REJECTED": {"UNDER_REVIEW"},
    "VERIFIED": {"UNDER_REVIEW", "SUSPENDED"},
    "SUSPENDED": {"UNDER_REVIEW"},
}


def require_review_reason(target_status: str, remarks: str | None) -> None:
    """Reject decisions that would otherwise leave users without an explanation."""
    if target_status in {"ON_HOLD", "REJECTED", "SUSPENDED"} and not (remarks and len(remarks.strip()) >= 5):
        raise ValueError("A review reason is required for hold, rejection, and suspension decisions")


def mask_aadhaar_last_four(last_four: str) -> str:
    """Mask a provider-supplied suffix; callers must never pass a full ID."""
    if not re.fullmatch(r"\d{4}", last_four or ""):
        raise ValueError("Only a four-digit provider-supplied suffix can be masked")
    return f"XXXX-XXXX-{last_four}"


def validate_webhook_signature(
    *, secret: str, event_id: str, timestamp: str, body: bytes,
    signature: str, now: float | None = None, tolerance_seconds: int = 300,
) -> tuple[str, str]:
    """Validate ResQNet's normalized HMAC webhook envelope and freshness."""
    if not secret or not event_id or len(event_id) > 200:
        raise InvalidWebhook("Webhook is not configured")
    try:
        stamp = int(timestamp)
    except (TypeError, ValueError) as exc:
        raise InvalidWebhook("Webhook timestamp is invalid") from exc
    current = time.time() if now is None else now
    if abs(current - stamp) > tolerance_seconds:
        raise InvalidWebhook("Webhook timestamp is outside the allowed window")
    signed = event_id.encode() + b"." + timestamp.encode() + b"." + body
    expected = "sha256=" + hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature.strip()):
        raise InvalidWebhook("Webhook signature is invalid")
    return hashlib.sha256(event_id.encode()).hexdigest(), hashlib.sha256(body).hexdigest()


def now_utc() -> datetime:
    return datetime.now(timezone.utc)
