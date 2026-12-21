"""Allowlisted, content-free provider failure classification."""
from __future__ import annotations


def classify_provider_error(exc: Exception) -> str:
    """Classify bounded provider errors without retaining raw exception text."""
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen and len(seen) < 6:
        seen.add(id(current))
        response = getattr(current, "response", None)
        status = getattr(response, "status_code", None) or getattr(current, "status_code", None)
        if status in {401, 403}:
            return "PROVIDER_AUTHENTICATION_FAILED"
        if status == 429:
            return "PROVIDER_RATE_LIMITED"
        if status in {408, 504} or "timeout" in type(current).__name__.lower():
            return "PROVIDER_TIMEOUT"
        if isinstance(status, int) and status >= 500:
            return "PROVIDER_UNAVAILABLE"
        if status == 400:
            return "PROVIDER_REQUEST_REJECTED"
        current = current.__cause__ or current.__context__
    return "PROVIDER_CALL_FAILED"
