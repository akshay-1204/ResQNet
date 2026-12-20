"""Authoritative disaster lifecycle, configuration history, and eligibility."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.models.models import (
    AffectedArea, DisasterEvent, DisasterLifecycleEvent, EmergencyReport, ReliefRequest,
    DisasterZoneConfiguration, LocationClassificationHistory,
)
from app.services.geospatial import ZoneClassification, classify_location

REQUEST_STATUSES = {"ACTIVE", "RESPONSE"}
SUPPORT_OFFER_STATUSES = {"ACTIVE", "RESPONSE"}
LEGACY_STATUS_MAP = {"CONTAINED": "RESPONSE", "RESOLVED": "RECOVERY"}
LIFECYCLE_TRANSITIONS = {
    "DRAFT": {"ACTIVE", "CLOSED"},
    "ACTIVE": {"RESPONSE", "CLOSED"},
    "RESPONSE": {"RECOVERY", "CLOSED"},
    "RECOVERY": {"RESPONSE", "CLOSED"},
    "CLOSED": set(),
}


def allows_new_relief_requests(disaster: DisasterEvent, now: datetime | None = None) -> bool:
    now = now or datetime.now(timezone.utc)
    started = disaster.started_at
    if started and started.tzinfo is None:
        started = started.replace(tzinfo=timezone.utc)
    end = disaster.expected_end_at
    if end and end.tzinfo is None:
        end = end.replace(tzinfo=timezone.utc)
    return disaster.status in REQUEST_STATUSES and (started is None or started <= now) and (end is None or now <= end)


def allows_support_offers(disaster: DisasterEvent, now: datetime | None = None) -> bool:
    now = now or datetime.now(timezone.utc)
    started = disaster.started_at
    if started and started.tzinfo is None:
        started = started.replace(tzinfo=timezone.utc)
    return disaster.status in SUPPORT_OFFER_STATUSES and (started is None or started <= now)


def configuration_snapshot(db: Session, disaster: DisasterEvent, actor_id: int | None, reason: str, effective_at: datetime | None = None) -> DisasterZoneConfiguration | None:
    areas = db.query(AffectedArea).filter(AffectedArea.disaster_id == disaster.id).order_by(AffectedArea.id).all()
    snapshot_areas = [{
        "area_id": area.id, "name": area.name, "state": area.state,
        "district": area.district, "city": area.city, "mandal": area.mandal,
        "village": area.village, "ward": area.ward, "locality": area.locality,
        "postal_code": area.postal_code, "status": area.status,
    } for area in areas]
    disaster.zone_config_version += 1
    record = DisasterZoneConfiguration(
        disaster_id=disaster.id, version=disaster.zone_config_version,
        latitude=disaster.latitude, longitude=disaster.longitude,
        red_radius_km=disaster.red_radius_km, yellow_radius_km=disaster.yellow_radius_km,
        green_radius_km=disaster.green_radius_km, created_by_id=actor_id,
        reason=reason.strip(), effective_at=effective_at or datetime.now(timezone.utc),
        affected_areas_snapshot=snapshot_areas,
    )
    db.add(record)
    db.flush()
    return record


def transition_disaster(db: Session, disaster: DisasterEvent, target: str, actor_id: int, reason: str | None = None) -> None:
    target = LEGACY_STATUS_MAP.get(target.upper(), target.upper())
    current = LEGACY_STATUS_MAP.get(disaster.status.upper(), disaster.status.upper())
    if target == current:
        return
    if target not in LIFECYCLE_TRANSITIONS.get(current, set()):
        raise ValueError(f"Disaster cannot transition from {current} to {target}")
    if target == "ACTIVE":
        if disaster.latitude is None or disaster.longitude is None:
            raise ValueError("Epicentre coordinates are required before activation")
        if None in (disaster.red_radius_km, disaster.yellow_radius_km, disaster.green_radius_km):
            raise ValueError("Red, Yellow, and Green zone radii are required before activation")
        if disaster.zone_config_version < 1:
            raise ValueError("A versioned geographic configuration is required before activation")
        if not db.query(AffectedArea.id).filter(AffectedArea.disaster_id == disaster.id, AffectedArea.status == "ACTIVE").first():
            raise ValueError("At least one affected administrative area is required before activation")
        now = datetime.now(timezone.utc)
        started = disaster.started_at
        if started.tzinfo is None:
            started = started.replace(tzinfo=timezone.utc)
        if started > now:
            raise ValueError("A disaster cannot be activated before its start time")
        if disaster.expected_end_at and disaster.expected_end_at < disaster.started_at:
            raise ValueError("Expected end must be on or after disaster start")
        disaster.activated_at = now
    if target == "CLOSED":
        disaster.closed_at = datetime.now(timezone.utc)
    previous = disaster.status
    disaster.status = target
    db.add(DisasterLifecycleEvent(disaster_id=disaster.id, from_status=previous, to_status=target, actor_user_id=actor_id, reason=reason))


def _norm(value: str | None) -> str | None:
    return " ".join(value.casefold().split()) if value and value.strip() else None


def administrative_area_membership(db: Session, disaster_id: int, address: dict) -> tuple[bool | None, bool]:
    """Return (match, configured); None with configured=True means incomplete address data."""
    areas = db.query(AffectedArea).filter(AffectedArea.disaster_id == disaster_id, AffectedArea.status == "ACTIVE").all()
    if not areas:
        return None, False
    fields = ("state", "district", "city", "mandal", "village", "ward", "locality", "postal_code")
    address_values = {field: _norm(address.get(field)) for field in fields}
    comparable = False
    incomplete = False
    for area in areas:
        area_values = {field: _norm(getattr(area, field)) for field in fields}
        required = {field: value for field, value in area_values.items() if value is not None}
        if required and not all(address_values[field] is not None for field in required):
            incomplete = True
            continue
        if required:
            comparable = True
        if required and all(address_values[field] == value for field, value in required.items()):
            return True, True
    if incomplete:
        return None, True
    return (False, True) if comparable else (None, True)


def classify_for_disaster(
    disaster: DisasterEvent,
    location: dict,
    now: datetime | None = None,
    *,
    require_fresh_capture: bool = True,
) -> ZoneClassification:
    return classify_location(
        latitude=location.get("latitude"), longitude=location.get("longitude"),
        epicenter_latitude=disaster.latitude, epicenter_longitude=disaster.longitude,
        red_radius_km=disaster.red_radius_km, yellow_radius_km=disaster.yellow_radius_km,
        green_radius_km=disaster.green_radius_km, config_version=disaster.zone_config_version,
        accuracy_m=location.get("accuracy_m"), captured_at=location.get("captured_at"),
        confirmed=bool(location.get("confirmed")), source=location.get("source"), now=now,
        require_fresh_capture=require_fresh_capture,
    )


def disaster_eligibility(
    db: Session,
    disaster: DisasterEvent,
    location: dict,
    category: str | list[str] | None = None,
    *,
    support_offer: bool = False,
    require_fresh_capture: bool = True,
) -> tuple[str, str, ZoneClassification]:
    """Validate disaster eligibility for either new evidence or persisted evidence.

    New public submissions use the fresh-capture default. Services passing a
    previously accepted, consented incident location must explicitly disable
    only the age check while retaining all geometry and uncertainty checks.
    """
    now = datetime.now(timezone.utc)
    result = classify_for_disaster(
        disaster, location, now,
        require_fresh_capture=require_fresh_capture,
    )
    if disaster.status == "CLOSED":
        return "DISASTER_CLOSED", "This operation is closed; submit an emergency report if immediate help is needed.", result
    if not (allows_support_offers(disaster, now) if support_offer else allows_new_relief_requests(disaster, now)):
        return "DISASTER_INACTIVE", "The disaster is not accepting this type of new activity.", result
    started = disaster.started_at
    if started and started.tzinfo is None:
        started = started.replace(tzinfo=timezone.utc)
    if started and started > now:
        return "DISASTER_INACTIVE", "The disaster operation has not started yet.", result
    if disaster.expected_end_at:
        end = disaster.expected_end_at
        if end.tzinfo is None:
            end = end.replace(tzinfo=timezone.utc)
        if now > end:
            return "DISASTER_INACTIVE", "The configured operation period has ended; request manual review.", result
    aliases = {"WATER": "DRINKING_WATER", "MEDICAL": "MEDICAL_ASSISTANCE",
               "RESCUE": "EMERGENCY_RESCUE", "SHELTER": "TEMPORARY_SHELTER",
               "TRANSPORT": "TRANSPORTATION", "SANITATION": "SANITATION_SUPPLIES",
               "OTHER": "OTHER_ESSENTIAL_ASSISTANCE"}
    supported = {aliases.get(str(item).strip().upper(), str(item).strip().upper()) for item in (disaster.supported_relief_categories or [])}
    requested_categories = [category] if isinstance(category, str) else (category or [])
    normalized_categories = {aliases.get(item.strip().upper(), item.strip().upper()) for item in requested_categories}
    unsupported_categories = normalized_categories - supported
    if unsupported_categories:
        return "CATEGORY_NOT_SUPPORTED", "This disaster is not configured for every requested relief category.", result
    membership, areas_configured = administrative_area_membership(db, disaster.id, location)
    if result.zone == "UNKNOWN":
        if membership is True:
            return "MANUAL_REVIEW_REQUIRED", "Administrative area matches, but geographic classification is unavailable or uncertain.", result
        if membership is False:
            return "OUTSIDE_AFFECTED_AREA", "The confirmed administrative location does not match a configured affected area.", result
        if areas_configured:
            return "MANUAL_REVIEW_REQUIRED", "Incident address does not contain enough administrative detail for verification.", result
        return "LOCATION_UNCONFIRMED", result.reason or "Location requires authorized manual review.", result
    if membership is False:
        if result.zone in {"RED", "YELLOW", "GREEN"}:
            return "MANUAL_REVIEW_REQUIRED", "Geographic boundary and administrative area do not agree.", result
        return "OUTSIDE_AFFECTED_AREA", "The confirmed location does not match a configured affected area.", result
    if result.zone == "OUTSIDE":
        if membership is True or (membership is None and areas_configured):
            return "MANUAL_REVIEW_REQUIRED", "Administrative area and configured geographic boundary do not agree or cannot be compared.", result
        return "OUTSIDE_AFFECTED_AREA", "The location is outside the configured outer radius.", result
    if membership is None and areas_configured:
        return "MANUAL_REVIEW_REQUIRED", "Location is inside the circle, but administrative affected-area membership is uncertain.", result
    if membership is None:
        return "MANUAL_REVIEW_REQUIRED", "Location is inside the circle, but no administrative affected areas are configured.", result
    if membership is True:
        return "ELIGIBLE", "Location matches an administrative affected area and geographic zone.", result
    return "MANUAL_REVIEW_REQUIRED", "Location membership could not be confirmed.", result


def record_location_history(db: Session, *, disaster: DisasterEvent, result: ZoneClassification, source: str, request_id: int | None = None, emergency_report_id: int | None = None) -> None:
    db.add(LocationClassificationHistory(
        disaster_id=disaster.id, request_id=request_id, emergency_report_id=emergency_report_id,
        zone=result.zone, distance_km=result.distance_km, accuracy_m=result.accuracy_m,
        uncertain=result.uncertain, config_version=result.config_version, location_source=source,
        classified_at=result.classified_at,
    ))


def reclassify_confirmed_locations(db: Session, disaster: DisasterEvent) -> int:
    """Refresh current classifications and append history; never overwrite history."""
    count = 0
    requests = db.query(ReliefRequest).filter(
        ReliefRequest.disaster_id == disaster.id,
        ReliefRequest.location_confirmed.is_(True),
        ReliefRequest.latitude.isnot(None),
    ).with_for_update().all()
    reports = db.query(EmergencyReport).filter(
        EmergencyReport.disaster_id == disaster.id,
        EmergencyReport.location_confirmed.is_(True),
        EmergencyReport.latitude.isnot(None),
    ).with_for_update().all()
    for item, is_report in [(row, False) for row in requests] + [(row, True) for row in reports]:
        location = {
            "latitude": item.latitude, "longitude": item.longitude,
            "accuracy_m": item.location_accuracy_m,
            "captured_at": item.location_captured_at,
            "source": item.location_source, "confirmed": item.location_confirmed,
        }
        classification = classify_for_disaster(
            disaster, location, require_fresh_capture=False,
        )
        item.location_zone = classification.zone
        item.location_distance_km = classification.distance_km
        item.location_config_version = classification.config_version
        item.location_classified_at = classification.classified_at
        item.location_uncertain = classification.uncertain
        record_location_history(
            db, disaster=disaster, result=classification, source=item.location_source,
            emergency_report_id=item.id if is_report else None,
            request_id=None if is_report else item.id,
        )
        count += 1
    return count
