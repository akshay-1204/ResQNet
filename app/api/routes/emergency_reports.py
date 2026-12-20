"""Emergency reporting remains available outside disaster eligibility gates."""
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.core.dependencies import require_roles
from app.database.db import get_db
from app.models.models import AuditLog, DisasterEvent, EmergencyReport, User
from app.schemas.disaster import EmergencyReportCreate, EmergencyReportResponse, EmergencyReportStatusUpdate
from app.services.auth_service import enforce_rate_limit
from app.services.disaster_operations import disaster_eligibility, record_location_history

router = APIRouter(prefix="/emergency-reports", tags=["Emergency Reporting"])
PUBLIC_REPORT_ROLES = ("CITIZEN", "VOLUNTEER", "ORGANIZATION")
REPORT_STATUSES = {"RECEIVED", "UNDER_REVIEW", "REFERRED", "RESOLVED", "CLOSED"}
REPORT_TRANSITIONS = {
    "RECEIVED": {"UNDER_REVIEW", "REFERRED", "CLOSED"},
    "UNDER_REVIEW": {"REFERRED", "RESOLVED", "CLOSED"},
    "REFERRED": {"UNDER_REVIEW", "RESOLVED", "CLOSED"},
    "RESOLVED": {"CLOSED"},
    "CLOSED": set(),
}


def _location(payload: EmergencyReportCreate) -> dict:
    return {
        "latitude": payload.latitude, "longitude": payload.longitude,
        "accuracy_m": payload.accuracy_m, "captured_at": payload.captured_at,
        "source": payload.source, "confirmed": payload.confirmed,
        "state": payload.state, "district": payload.district, "city": payload.city,
        "mandal": payload.mandal, "village": payload.village, "ward": payload.ward,
        "locality": payload.locality, "postal_code": payload.postal_code,
    }


@router.post("/", response_model=EmergencyReportResponse, status_code=201)
def submit_emergency_report(
    payload: EmergencyReportCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(*PUBLIC_REPORT_ROLES)),
):
    enforce_rate_limit(db, request, scope="emergency_report", identity=str(current_user.id), limit=8, window_seconds=3600, block_seconds=3600)
    disaster = None
    outcome = "MANUAL_REVIEW_REQUIRED"
    classification = None
    if payload.disaster_id is not None:
        disaster = db.query(DisasterEvent).filter(DisasterEvent.id == payload.disaster_id).first()
        if disaster is None:
            raise HTTPException(status_code=404, detail="Selected disaster was not found")
        outcome, _reason, classification = disaster_eligibility(db, disaster, _location(payload))
    report = EmergencyReport(
        disaster_id=disaster.id if disaster else None,
        reporter_user_id=current_user.id,
        report_type=payload.report_type.strip().upper(),
        description=payload.description.strip(),
        location=payload.location.strip(),
        latitude=payload.latitude, longitude=payload.longitude,
        location_accuracy_m=payload.accuracy_m, location_source=payload.source,
        location_confirmed=payload.confirmed, location_captured_at=payload.captured_at,
        state=payload.state, district=payload.district, city=payload.city,
        mandal=payload.mandal, village=payload.village, ward=payload.ward,
        colony=payload.colony, locality=payload.locality, postal_code=payload.postal_code,
        location_zone=classification.zone if classification else "UNKNOWN",
        location_distance_km=classification.distance_km if classification else None,
        location_config_version=classification.config_version if classification else None,
        location_classified_at=classification.classified_at if classification else None,
        location_uncertain=classification.uncertain if classification else True,
        eligibility_outcome=outcome,
    )
    db.add(report)
    db.flush()
    if disaster is not None and classification is not None:
        record_location_history(db, disaster=disaster, result=classification, source=payload.source, emergency_report_id=report.id)
    # Audit metadata intentionally excludes descriptions, addresses and GPS.
    db.add(AuditLog(user_id=current_user.id, action="EMERGENCY_REPORT_RECEIVED", entity_type="EMERGENCY_REPORT", entity_id=report.id, description=f"{report.public_reference_id}: received for authorized review"))
    db.commit()
    db.refresh(report)
    return EmergencyReportResponse(
        id=report.id, public_reference_id=report.public_reference_id,
        disaster_id=report.disaster_id, report_type=report.report_type,
        status=report.status, location_zone=report.location_zone,
        created_at=report.created_at,
        message="Report received for authorized review. Submission does not guarantee emergency service dispatch.",
    )


@router.get("/me", response_model=list[EmergencyReportResponse])
def my_emergency_reports(db: Session = Depends(get_db), current_user: User = Depends(require_roles(*PUBLIC_REPORT_ROLES))):
    rows = db.query(EmergencyReport).filter(EmergencyReport.reporter_user_id == current_user.id).order_by(EmergencyReport.created_at.desc()).all()
    return [EmergencyReportResponse(
        id=r.id, public_reference_id=r.public_reference_id, disaster_id=r.disaster_id,
        report_type=r.report_type, status=r.status, location_zone=r.location_zone,
        created_at=r.created_at,
    ) for r in rows]


@router.get("/admin/queue")
def emergency_report_queue(db: Session = Depends(get_db), current_user: User = Depends(require_roles("ADMIN"))):
    rows = db.query(EmergencyReport).filter(EmergencyReport.status.in_(("RECEIVED", "UNDER_REVIEW", "REFERRED"))).order_by(EmergencyReport.created_at.asc()).all()
    return [{
        "id": row.id, "public_reference_id": row.public_reference_id,
        "disaster_id": row.disaster_id, "report_type": row.report_type,
        "status": row.status, "location_zone": row.location_zone,
        "eligibility_outcome": row.eligibility_outcome,
        "state": row.state, "district": row.district, "city": row.city,
        "created_at": row.created_at,
    } for row in rows]


@router.get("/admin/{report_id}")
def emergency_report_detail(report_id: int, db: Session = Depends(get_db), current_user: User = Depends(require_roles("ADMIN"))):
    row = db.query(EmergencyReport).filter(EmergencyReport.id == report_id).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Emergency report not found")
    return {
        "id": row.id, "public_reference_id": row.public_reference_id,
        "disaster_id": row.disaster_id, "report_type": row.report_type,
        "description": row.description, "status": row.status,
        "location": row.location, "latitude": row.latitude,
        "longitude": row.longitude, "accuracy_m": row.location_accuracy_m,
        "source": row.location_source, "confirmed": row.location_confirmed,
        "zone": row.location_zone, "distance_km": row.location_distance_km,
        "eligibility_outcome": row.eligibility_outcome,
        "state": row.state, "district": row.district, "city": row.city,
        "mandal": row.mandal, "village": row.village, "ward": row.ward,
        "colony": row.colony, "locality": row.locality, "postal_code": row.postal_code,
        "created_at": row.created_at,
    }


@router.patch("/admin/{report_id}/status")
def update_emergency_report_status(report_id: int, payload: EmergencyReportStatusUpdate, db: Session = Depends(get_db), current_user: User = Depends(require_roles("ADMIN"))):
    target = payload.status
    row = db.query(EmergencyReport).filter(EmergencyReport.id == report_id).with_for_update().first()
    if row is None:
        raise HTTPException(status_code=404, detail="Emergency report not found")
    if target != row.status and target not in REPORT_TRANSITIONS.get(row.status, set()):
        raise HTTPException(status_code=409, detail="That emergency report transition is not allowed")
    previous = row.status
    row.status = target
    row.reviewed_by_id = current_user.id
    row.reviewed_at = datetime.now(timezone.utc)
    # Free-form reviewer text may accidentally contain a private address or
    # contact detail. Keep it out of audit logs until a safe review-note field
    # with a retention/redaction policy is introduced.
    db.add(AuditLog(user_id=current_user.id, action="EMERGENCY_REPORT_REVIEWED", entity_type="EMERGENCY_REPORT", entity_id=row.id, description=f"{row.public_reference_id}: {previous} to {target}"))
    db.commit()
    return {"id": row.id, "public_reference_id": row.public_reference_id, "status": row.status}
