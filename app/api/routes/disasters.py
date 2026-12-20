"""Administrator-controlled disaster lifecycle and public discovery APIs."""
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.dependencies import get_current_user, require_roles
from app.database.db import get_db
from app.models.models import (
    AffectedArea, AuditLog, DisasterEvent, DisasterLifecycleEvent,
    DisasterZoneConfiguration, EmergencyReport, LocationClassificationHistory,
    ReliefRequest, User, Volunteer, OrganizationApplicant, Organization,
)
from app.schemas.disaster import (
    AffectedAreaCreate, DisasterCreate, DisasterDiscoveryRequest,
    DisasterDiscoveryResponse, DisasterResponse, DisasterStatusUpdate,
    DisasterUpdate, DisasterZoneUpdate, EmergencyInstructionsUpdate,
)
from app.services.disaster_operations import (
    LEGACY_STATUS_MAP, allows_new_relief_requests, classify_for_disaster,
    configuration_snapshot, disaster_eligibility, record_location_history,
    reclassify_confirmed_locations, transition_disaster,
)
from app.services.phone_verification import phone_verification
from app.services.relief_operations import organization_operationally_eligible

router = APIRouter(prefix="/disasters", tags=["Disaster Management"])
PUBLIC_ROLES = ("CITIZEN", "VOLUNTEER", "ORGANIZATION", "SHELTER_MANAGER", "RELIEF_COORDINATOR", "ADMIN")
REQUEST_STATUSES = ("ACTIVE", "RESPONSE")
DISCOVERY_STATUSES = ("ACTIVE", "RESPONSE", "RECOVERY")


def _audit(db: Session, user: User, action: str, disaster: DisasterEvent, message: str) -> None:
    db.add(AuditLog(
        user_id=user.id, action=action, entity_type="DISASTER",
        entity_id=disaster.id, description=f"{disaster.public_reference_id}: {message[:250]}",
    ))


def _get_disaster(db: Session, disaster_id: int, *, lock: bool = False) -> DisasterEvent:
    query = db.query(DisasterEvent).filter(DisasterEvent.id == disaster_id)
    if lock:
        query = query.with_for_update()
    disaster = query.first()
    if not disaster:
        raise HTTPException(status_code=404, detail="Disaster not found")
    return disaster


def _classification_json(disaster: DisasterEvent, location: dict) -> dict:
    result = classify_for_disaster(disaster, location)
    return {
        "disaster_reference_id": disaster.public_reference_id,
        "distance_km": result.distance_km,
        "zone": result.zone,
        "classified_at": result.classified_at,
        "location_accuracy_m": result.accuracy_m,
        "config_version": result.config_version,
        "confidence": result.confidence,
        "uncertainty_indicator": result.uncertain,
        "uncertainty_reason": result.reason,
    }


def _discovery_response(disaster: DisasterEvent, *, classification: dict | None, eligibility: str, reason: str):
    base = DisasterResponse.model_validate(disaster).model_dump()
    return DisasterDiscoveryResponse.model_validate({
        **base, "classification": classification,
        "eligibility": eligibility, "eligibility_reason": reason,
    })


def _operational_area_match(db: Session, user: User, disaster: DisasterEvent) -> tuple[bool, str]:
    areas = db.query(AffectedArea).filter(AffectedArea.disaster_id == disaster.id, AffectedArea.status == "ACTIVE").all()
    names = {" ".join(a.name.casefold().split()) for a in areas}
    names |= {" ".join(str(getattr(a, key)).casefold().split()) for a in areas for key in ("state", "district", "city", "mandal", "village", "ward", "locality") if getattr(a, key)}
    if user.role.upper() == "VOLUNTEER":
        profile = db.query(Volunteer).filter(Volunteer.user_id == user.id).first()
        configured = profile.operational_areas if profile and isinstance(profile.operational_areas, list) else []
        approved = bool(profile and profile.verification_status == "VERIFIED" and profile.identity_verification_status == "VERIFIED" and profile.operational_readiness_status == "READY" and phone_verification(db, user).is_genuine)
    elif user.role.upper() in {"NGO", "ORGANIZATION"}:
        applicant = db.query(OrganizationApplicant).filter(OrganizationApplicant.user_id == user.id).first()
        org = db.query(Organization).filter(Organization.id == applicant.organization_id).first() if applicant else None
        configured = org.operational_areas if org and isinstance(org.operational_areas, list) else []
        approved = bool(org and organization_operationally_eligible(db, org) and phone_verification(db, user).is_genuine)
    else:
        return True, ""
    if not approved:
        return False, "OPERATIONAL_NOT_VERIFIED"
    if not configured:
        return False, "OPERATIONAL_AREAS_NOT_CONFIGURED"
    normalized = {" ".join(str(value).casefold().split()) for value in configured if str(value).strip()}
    if normalized & names:
        return True, ""
    return False, "NO_OPERATIONAL_AREA_MATCH"


@router.post("/", response_model=DisasterResponse, status_code=status.HTTP_201_CREATED)
def create_disaster(payload: DisasterCreate, db: Session = Depends(get_db), current_user: User = Depends(require_roles("ADMIN"))):
    disaster = DisasterEvent(**payload.model_dump(), status="DRAFT", created_by_id=current_user.id)
    db.add(disaster)
    db.flush()
    db.add(DisasterLifecycleEvent(disaster_id=disaster.id, from_status=None, to_status="DRAFT", actor_user_id=current_user.id, reason="Disaster draft created"))
    _audit(db, current_user, "DISASTER_CREATED", disaster, "Draft created")
    db.commit()
    db.refresh(disaster)
    return disaster


@router.get("/", response_model=list[DisasterResponse])
def get_all_disasters(db: Session = Depends(get_db), current_user: User = Depends(require_roles(*PUBLIC_ROLES))):
    query = db.query(DisasterEvent)
    if current_user.role.upper() not in {"ADMIN", "RELIEF_COORDINATOR"}:
        query = query.filter(DisasterEvent.status.in_(DISCOVERY_STATUSES))
    return query.order_by(DisasterEvent.created_at.desc()).all()


@router.post("/discover", response_model=list[DisasterDiscoveryResponse])
def discover_disasters(payload: DisasterDiscoveryRequest, db: Session = Depends(get_db), current_user: User = Depends(require_roles(*PUBLIC_ROLES))):
    location = payload.model_dump()
    disasters = db.query(DisasterEvent).filter(DisasterEvent.status.in_(DISCOVERY_STATUSES)).order_by(DisasterEvent.started_at.desc()).all()
    results = []
    for disaster in disasters:
        if current_user.role.upper() in {"VOLUNTEER", "ORGANIZATION", "NGO"}:
            matched, reason = _operational_area_match(db, current_user, disaster)
            if not matched:
                classification = _classification_json(disaster, location) if payload.confirmed else None
                results.append(_discovery_response(
                    disaster, classification=classification, eligibility=reason,
                    reason="Disaster information is visible; operational participation requires verified approval and matching operational areas.",
                ))
                continue
        outcome, reason, classification = disaster_eligibility(db, disaster, location, payload.category)
        results.append(_discovery_response(disaster, classification={
                "disaster_reference_id": disaster.public_reference_id,
                "distance_km": classification.distance_km,
                "zone": classification.zone,
                "classified_at": classification.classified_at,
                "location_accuracy_m": classification.accuracy_m,
                "config_version": classification.config_version,
                "confidence": classification.confidence,
                "uncertainty_indicator": classification.uncertain,
                "uncertainty_reason": classification.reason,
            }, eligibility=outcome, reason=reason))
    return results


@router.get("/{disaster_id}", response_model=DisasterResponse)
def get_disaster_by_id(disaster_id: int, db: Session = Depends(get_db), current_user: User = Depends(require_roles(*PUBLIC_ROLES))):
    disaster = _get_disaster(db, disaster_id)
    if disaster.status == "DRAFT" and current_user.role.upper() not in {"ADMIN", "RELIEF_COORDINATOR"}:
        raise HTTPException(status_code=404, detail="Disaster not found")
    return disaster


@router.put("/{disaster_id}", response_model=DisasterResponse)
def update_disaster(disaster_id: int, payload: DisasterUpdate, db: Session = Depends(get_db), current_user: User = Depends(require_roles("ADMIN"))):
    disaster = _get_disaster(db, disaster_id, lock=True)
    if disaster.status == "CLOSED":
        raise HTTPException(status_code=409, detail="Closed disasters are historical records and cannot be edited")
    values = payload.model_dump(exclude_unset=True)
    start = values.get("started_at", disaster.started_at)
    end = values.get("expected_end_at", disaster.expected_end_at)
    if end is not None and end < start:
        raise HTTPException(status_code=422, detail="Expected end must be on or after disaster start")
    for field, value in values.items():
        setattr(disaster, field, value)
    disaster.updated_at = datetime.now(timezone.utc)
    _audit(db, current_user, "DISASTER_UPDATED", disaster, "Operational disaster details updated")
    db.commit()
    db.refresh(disaster)
    return disaster


@router.patch("/{disaster_id}/status", response_model=DisasterResponse)
def update_disaster_status(disaster_id: int, payload: DisasterStatusUpdate, db: Session = Depends(get_db), current_user: User = Depends(require_roles("ADMIN"))):
    disaster = _get_disaster(db, disaster_id, lock=True)
    try:
        transition_disaster(db, disaster, payload.status, current_user.id, payload.reason)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    _audit(db, current_user, "DISASTER_STATUS_CHANGED", disaster, f"Lifecycle changed to {disaster.status}")
    db.commit()
    db.refresh(disaster)
    return disaster


@router.patch("/{disaster_id}/severity", response_model=DisasterResponse)
def update_disaster_severity(disaster_id: int, payload: DisasterUpdate, db: Session = Depends(get_db), current_user: User = Depends(require_roles("ADMIN"))):
    if payload.severity is None:
        raise HTTPException(status_code=422, detail="severity is required")
    disaster = _get_disaster(db, disaster_id, lock=True)
    if disaster.status == "CLOSED":
        raise HTTPException(status_code=409, detail="Closed disasters cannot be changed")
    disaster.severity = payload.severity
    _audit(db, current_user, "DISASTER_SEVERITY_CHANGED", disaster, f"Severity changed to {payload.severity}")
    db.commit()
    db.refresh(disaster)
    return disaster


@router.put("/{disaster_id}/zones", response_model=DisasterResponse)
def update_disaster_zones(disaster_id: int, payload: DisasterZoneUpdate, db: Session = Depends(get_db), current_user: User = Depends(require_roles("ADMIN"))):
    disaster = _get_disaster(db, disaster_id, lock=True)
    if disaster.status == "CLOSED":
        raise HTTPException(status_code=409, detail="Closed disaster zone configuration is immutable")
    for name in ("latitude", "longitude", "red_radius_km", "yellow_radius_km", "green_radius_km"):
        setattr(disaster, name, getattr(payload, name))
    disaster.updated_at = datetime.now(timezone.utc)
    configuration_snapshot(db, disaster, current_user.id, payload.reason, payload.effective_at)
    reclassify_confirmed_locations(db, disaster)
    _audit(db, current_user, "DISASTER_ZONES_UPDATED", disaster, f"Zone configuration version {disaster.zone_config_version} updated: {payload.reason}")
    db.commit()
    db.refresh(disaster)
    return disaster


@router.get("/{disaster_id}/configuration-history")
def get_configuration_history(disaster_id: int, db: Session = Depends(get_db), current_user: User = Depends(require_roles("ADMIN", "RELIEF_COORDINATOR"))):
    _get_disaster(db, disaster_id)
    rows = db.query(DisasterZoneConfiguration).filter(DisasterZoneConfiguration.disaster_id == disaster_id).order_by(DisasterZoneConfiguration.version.asc()).all()
    return [{"version": row.version, "latitude": row.latitude, "longitude": row.longitude,
             "red_radius_km": row.red_radius_km, "yellow_radius_km": row.yellow_radius_km,
             "green_radius_km": row.green_radius_km, "affected_areas": row.affected_areas_snapshot,
             "effective_at": row.effective_at, "created_by_id": row.created_by_id,
             "reason": row.reason} for row in rows]


@router.post("/{disaster_id}/affected-areas", status_code=201)
def add_affected_area(disaster_id: int, payload: AffectedAreaCreate, db: Session = Depends(get_db), current_user: User = Depends(require_roles("ADMIN"))):
    disaster = _get_disaster(db, disaster_id, lock=True)
    if disaster.status == "CLOSED":
        raise HTTPException(status_code=409, detail="Closed disaster configuration is immutable")
    area = AffectedArea(disaster_id=disaster.id, created_by_id=current_user.id, **payload.model_dump())
    db.add(area)
    db.flush()
    configuration_snapshot(db, disaster, current_user.id, f"Affected area added: {area.name}")
    reclassify_confirmed_locations(db, disaster)
    _audit(db, current_user, "DISASTER_AREA_ADDED", disaster, "Affected administrative area added")
    db.commit()
    db.refresh(area)
    return area


@router.put("/{disaster_id}/affected-areas/{area_id}")
def update_affected_area(disaster_id: int, area_id: int, payload: AffectedAreaCreate, db: Session = Depends(get_db), current_user: User = Depends(require_roles("ADMIN"))):
    disaster = _get_disaster(db, disaster_id, lock=True)
    if disaster.status == "CLOSED":
        raise HTTPException(status_code=409, detail="Closed disaster configuration is immutable")
    area = db.query(AffectedArea).filter(AffectedArea.id == area_id, AffectedArea.disaster_id == disaster.id).with_for_update().first()
    if area is None:
        raise HTTPException(status_code=404, detail="Affected area not found")
    for key, value in payload.model_dump().items():
        setattr(area, key, value)
    configuration_snapshot(db, disaster, current_user.id, f"Affected area updated: {area.name}")
    reclassify_confirmed_locations(db, disaster)
    _audit(db, current_user, "DISASTER_AREA_UPDATED", disaster, "Affected administrative area updated")
    db.commit()
    db.refresh(area)
    return area


@router.delete("/{disaster_id}/affected-areas/{area_id}")
def deactivate_affected_area(disaster_id: int, area_id: int, db: Session = Depends(get_db), current_user: User = Depends(require_roles("ADMIN"))):
    disaster = _get_disaster(db, disaster_id, lock=True)
    if disaster.status == "CLOSED":
        raise HTTPException(status_code=409, detail="Closed disaster configuration is immutable")
    area = db.query(AffectedArea).filter(AffectedArea.id == area_id, AffectedArea.disaster_id == disaster.id).with_for_update().first()
    if area is None:
        raise HTTPException(status_code=404, detail="Affected area not found")
    area.status = "INACTIVE"
    configuration_snapshot(db, disaster, current_user.id, f"Affected area deactivated: {area.name}")
    reclassify_confirmed_locations(db, disaster)
    _audit(db, current_user, "DISASTER_AREA_DEACTIVATED", disaster, "Affected administrative area deactivated")
    db.commit()
    return {"deactivated": True, "area_id": area.id}


@router.patch("/{disaster_id}/instructions", response_model=DisasterResponse)
def update_emergency_instructions(disaster_id: int, payload: EmergencyInstructionsUpdate, db: Session = Depends(get_db), current_user: User = Depends(require_roles("ADMIN"))):
    disaster = _get_disaster(db, disaster_id, lock=True)
    if disaster.status == "CLOSED":
        raise HTTPException(status_code=409, detail="Closed disaster instructions are historical")
    disaster.emergency_instructions = payload.instructions
    _audit(db, current_user, "DISASTER_INSTRUCTIONS_UPDATED", disaster, "Emergency instructions updated")
    db.commit()
    db.refresh(disaster)
    return disaster


@router.get("/{disaster_id}/requests")
def get_disaster_relief_requests(disaster_id: int, db: Session = Depends(get_db), current_user: User = Depends(require_roles("ADMIN", "RELIEF_COORDINATOR"))):
    _get_disaster(db, disaster_id)
    return db.query(ReliefRequest).filter(ReliefRequest.disaster_id == disaster_id).order_by(ReliefRequest.created_at.desc()).all()


@router.get("/{disaster_id}/zone-summary")
def get_zone_summary(disaster_id: int, db: Session = Depends(get_db), current_user: User = Depends(require_roles("ADMIN", "RELIEF_COORDINATOR"))):
    _get_disaster(db, disaster_id)
    rows = db.query(EmergencyReport.location_zone, func.count(EmergencyReport.id)).filter(EmergencyReport.disaster_id == disaster_id).group_by(EmergencyReport.location_zone).all()
    counts = {zone: count for zone, count in rows}
    return {zone: counts.get(zone, 0) for zone in ("RED", "YELLOW", "GREEN", "OUTSIDE", "UNKNOWN")}


@router.delete("/{disaster_id}")
def delete_disaster(disaster_id: int, db: Session = Depends(get_db), current_user: User = Depends(require_roles("ADMIN"))):
    _get_disaster(db, disaster_id)
    raise HTTPException(status_code=409, detail="Disasters are retained for audit; transition the disaster to CLOSED instead")
