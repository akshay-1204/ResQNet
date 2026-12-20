"""Deterministic, explainable relief triage, duplicate signals and lifecycle."""
from __future__ import annotations

import hashlib
import hmac
import json
import re
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.models.models import FraudReview, ReliefRequest, ReliefRequestStatusHistory
from app.core.security import purpose_digest, purpose_digest_candidates
from app.services.geospatial import haversine_distance_km

REQUEST_TRANSITIONS = {
    "SUBMITTED": {"PENDING_ANALYSIS", "AWAITING_APPROVAL", "MANUAL_REVIEW", "REJECTED", "CANCELLED"},
    "PENDING": {"PENDING_ANALYSIS", "AWAITING_APPROVAL", "MANUAL_REVIEW", "REJECTED", "CANCELLED"},
    "PENDING_ANALYSIS": {"AWAITING_APPROVAL", "MANUAL_REVIEW", "REJECTED", "CANCELLED"},
    "MANUAL_REVIEW": {"PENDING_ANALYSIS", "AWAITING_APPROVAL", "REJECTED", "CANCELLED"},
    "AWAITING_APPROVAL": {"MANUAL_REVIEW", "CANCELLED"},
    "APPROVED": set(), "DISPATCHED": set(), "IN_PROGRESS": set(),
    "PARTIALLY_FULFILLED": set(), "DELIVERED": set(), "COMPLETED": set(),
    "CANCELLED": set(), "REJECTED": set(),
    "CLOSED": set(),
}
LEGACY_REQUEST_STATUS = {"UNDER_REVIEW": "MANUAL_REVIEW"}

_CRITICAL = ("not breathing", "unconscious", "severe bleeding", "trapped", "buried", "swept away", "life threatening")
_HIGH = ("stranded", "evacuat", "water entering", "urgent medical", "emergency medicine", "insulin unavailable")
_MEDICAL = ("medical", "medicine", "medication", "doctor", "injury", "illness", "hospital")


def normalize_description(text: str) -> str:
    """Privacy-safe normalization for deterministic comparison; never logs input."""
    text = text.casefold()
    text = re.sub(r"\b[\w.+-]+@[\w.-]+\.[a-z]{2,}\b", " ", text)
    text = re.sub(r"\b(?:\+?\d[\d\s().-]{7,}\d)\b", " ", text)
    return " ".join(re.findall(r"[\w]+", text, flags=re.UNICODE))


def triage_request(*, description: str, assistance: list[str], people_count: int,
                   vulnerable_people: list[str], zone: str,
                   urgent_requirements: list[str] | None = None) -> tuple[str, list[str]]:
    """Preliminary operational priority, not a medical diagnosis."""
    text = normalize_description(description + " " + " ".join(urgent_requirements or []))
    categories = {value.upper() for value in assistance}
    reasons: list[str] = []
    if any(signal in text for signal in _CRITICAL):
        reasons.append("IMMEDIATE_LIFE_THREAT_REPORTED")
    if any(signal in text for signal in _HIGH):
        reasons.append("TIME_SENSITIVE_DANGER_REPORTED")
    if any(signal in text for signal in ("urgent", "immediate", "as soon as possible", "right now")):
        reasons.append("TIME_SENSITIVE_ASSISTANCE_REPORTED")
    if categories & {"EMERGENCY_RESCUE", "EVACUATION"}:
        reasons.append("RESCUE_OR_EVACUATION_REQUESTED")
    if categories & {"MEDICAL_ASSISTANCE", "ESSENTIAL_MEDICINES"} and any(word in text for word in _MEDICAL):
        reasons.append("MEDICAL_NEED_WITH_URGENCY_CONTEXT")
    if vulnerable_people:
        reasons.append("VULNERABLE_PEOPLE_REPORTED")
    if people_count >= 10:
        reasons.append("MULTIPLE_PEOPLE_AFFECTED")
    if zone == "RED":
        reasons.append("RED_GEOGRAPHIC_EXPOSURE_CONTEXT")
    if any(signal in text for signal in _CRITICAL):
        priority = "CRITICAL"
    elif any(signal in text for signal in _HIGH) or any(signal in text for signal in ("urgent", "immediate", "right now")) or categories & {"EMERGENCY_RESCUE", "EVACUATION"}:
        priority = "HIGH"
    elif reasons:
        priority = "MEDIUM"
    else:
        priority = "LOW"
    return priority, reasons or ["NO_DETERMINISTIC_URGENCY_SIGNAL_REPORTED"]


def payload_digest(payload: dict) -> str:
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return purpose_digest("relief-payload", encoded, legacy_context=b"resqnet/relief-payload/v1:")


def payload_digest_candidates(payload: dict) -> list[str]:
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return purpose_digest_candidates("relief-payload", encoded, legacy_context=b"resqnet/relief-payload/v1:")


def payload_digest_matches(payload: dict, stored: str | None) -> bool:
    return bool(stored) and any(hmac.compare_digest(candidate, stored) for candidate in payload_digest_candidates(payload))


def idempotency_digest(key: str) -> str:
    return purpose_digest("relief-idempotency", key.strip().encode("utf-8"), legacy_context=b"resqnet/relief-idempotency/v1:")


def idempotency_digest_candidates(key: str) -> list[str]:
    return purpose_digest_candidates("relief-idempotency", key.strip().encode("utf-8"), legacy_context=b"resqnet/relief-idempotency/v1:")


def fraud_signals(db: Session, request: ReliefRequest, *, identity_verified: bool) -> tuple[float, list[str]]:
    """Signals create a human-review case only; none automatically reject a request."""
    reasons: list[str] = []
    score = 0.0
    if not identity_verified:
        reasons.append("IDENTITY_NOT_VERIFIED_REVIEW_ONLY")
        score += 0.05
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=6)).replace(tzinfo=None)
    recent_count = db.query(ReliefRequest.id).filter(
        ReliefRequest.citizen_id == request.citizen_id,
        ReliefRequest.created_at >= cutoff,
        ReliefRequest.id != request.id,
    ).count()
    if recent_count >= 3:
        reasons.append("HIGH_REQUEST_FREQUENCY_REVIEW")
        score += 0.25
    previous_requests = db.query(ReliefRequest).filter(
        ReliefRequest.citizen_id == request.citizen_id,
        ReliefRequest.disaster_id == request.disaster_id,
        ReliefRequest.id != request.id,
    ).limit(100).all()
    requested_categories = frozenset(request.assistance_type or [])
    previous_category_request = any(frozenset(item.assistance_type or []) == requested_categories
                                    for item in previous_requests)
    if previous_category_request:
        reasons.append("REPEAT_ASSISTANCE_HISTORY_CONTEXT_ONLY")
        score += 0.05
    normalized = normalize_description(request.description)
    if normalized:
        duplicate_cutoff = (datetime.now(timezone.utc) - timedelta(days=7)).replace(tzinfo=None)
        candidates = db.query(ReliefRequest).filter(
            ReliefRequest.disaster_id == request.disaster_id,
            ReliefRequest.id != request.id,
            ReliefRequest.created_at >= duplicate_cutoff,
        ).limit(100).all()
        words = set(normalized.split())
        for candidate in candidates:
            if frozenset(candidate.assistance_type or []) != requested_categories:
                continue
            unresolved = candidate.status not in {"CANCELLED", "REJECTED", "COMPLETED", "CLOSED"}
            if unresolved and None not in (request.latitude, request.longitude, candidate.latitude, candidate.longitude):
                try:
                    distance = haversine_distance_km(request.latitude, request.longitude,
                                                     candidate.latitude, candidate.longitude)
                except ValueError:
                    distance = None
                if distance is not None and distance <= 1.0:
                    reasons.append("POSSIBLE_NEARBY_UNRESOLVED_REQUEST_REVIEW_ONLY")
                    score += 0.2
            other = set(normalize_description(candidate.description).split())
            if words and other and len(words & other) / len(words | other) >= 0.82:
                reasons.append("SIMILAR_UNRESOLVED_INCIDENT_REVIEW")
                score += 0.35
                break
    if request.people_count > 100:
        reasons.append("UNUSUALLY_LARGE_AFFECTED_POPULATION_REVIEW")
        score += 0.2
    if any(type(quantity) is int and quantity >= 1000 for quantity in (request.resource_requirements or {}).values()):
        reasons.append("UNUSUAL_RESOURCE_QUANTITY_REVIEW")
        score += 0.2
    return min(score, 1.0), reasons


def record_status_transition(db: Session, request: ReliefRequest, *, target: str,
                             actor_id: int | None, reason: str) -> None:
    target = target.upper()
    original_current = request.status.upper()
    current = LEGACY_REQUEST_STATUS.get(original_current, original_current)
    target = LEGACY_REQUEST_STATUS.get(target, target)
    if target == current:
        return
    if target not in REQUEST_TRANSITIONS.get(current, set()):
        raise ValueError(f"Request cannot transition from {current} to {target}")
    if target in {"APPROVED", "DISPATCHED", "IN_PROGRESS", "PARTIALLY_FULFILLED", "DELIVERED", "COMPLETED"}:
        raise ValueError("This transition requires the authorized allocation or delivery workflow")
    request.status = target
    db.add(ReliefRequestStatusHistory(
        request_id=request.id, prior_status=original_current, new_status=target,
        changed_by=actor_id, note=reason.strip(),
    ))


def append_authorized_workflow_status(db: Session, request: ReliefRequest, *,
                                     previous_status: str, new_status: str,
                                     actor_id: int | None, operation: str) -> None:
    """Record state changes made by an already-authorized HITL/delivery workflow."""
    db.add(ReliefRequestStatusHistory(
        request_id=request.id, prior_status=previous_status,
        new_status=new_status, changed_by=actor_id,
        note=f"Authorized {operation} workflow transition.",
    ))
