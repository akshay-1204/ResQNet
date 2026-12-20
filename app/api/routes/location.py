
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from app.database.db import get_db
from app.models.models import DisasterEvent, ReliefRequest, User, Citizen
from app.core.dependencies import get_current_user, require_roles
from app.schemas.disaster import DisasterDiscoveryRequest
from app.schemas.location import LocationResult, ReverseGeocodeRequest, ForwardGeocodeRequest

from app.ai.workflows.location_workflow import (
    build_location_workflow,
)

from app.api.routes.agent_runs import (
    create_agent_run_record,
    complete_agent_run_record,
)
from app.services.auth_service import enforce_rate_limit
from app.services.disaster_operations import disaster_eligibility, record_location_history
from app.services.geocoding import GeocodingUnavailable, forward_geocode, reverse_geocode


router = APIRouter(
    prefix="/location",
    tags=["Location Agent"],
)


@router.post("/classify")
def classify_disaster_location(
    payload: DisasterDiscoveryRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("ADMIN", "RELIEF_COORDINATOR", "CITIZEN", "VOLUNTEER", "ORGANIZATION")),
):
    """Calculate authoritative eligibility; never trusts a client-supplied zone."""
    outcomes = []
    location = payload.model_dump()
    for disaster in db.query(DisasterEvent).filter(DisasterEvent.status.in_(("ACTIVE", "RESPONSE", "RECOVERY", "CLOSED"))).order_by(DisasterEvent.started_at.desc()).all():
        outcome, reason, result = disaster_eligibility(db, disaster, location, payload.category)
        outcomes.append({
            "disaster_reference_id": disaster.public_reference_id,
            "disaster_id": disaster.id,
            "distance_km": result.distance_km,
            "zone": result.zone,
            "classified_at": result.classified_at,
            "location_accuracy_m": result.accuracy_m,
            "config_version": result.config_version,
            "confidence": result.confidence,
            "uncertainty_indicator": result.uncertain,
            "uncertainty_reason": result.reason,
            "eligibility": outcome,
            "eligibility_reason": reason,
        })
    return outcomes


@router.post("/geocode/reverse")
def location_reverse_geocode(payload: ReverseGeocodeRequest, request: Request, db: Session = Depends(get_db), current_user: User = Depends(require_roles("ADMIN", "RELIEF_COORDINATOR", "CITIZEN", "VOLUNTEER", "ORGANIZATION"))):
    enforce_rate_limit(db, request, scope="reverse_geocode", identity=str(current_user.id), limit=10, window_seconds=3600, block_seconds=3600)
    try:
        return reverse_geocode(payload.latitude, payload.longitude)
    except GeocodingUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/geocode/forward")
def location_forward_geocode(payload: ForwardGeocodeRequest, request: Request, db: Session = Depends(get_db), current_user: User = Depends(require_roles("ADMIN", "RELIEF_COORDINATOR", "CITIZEN", "VOLUNTEER", "ORGANIZATION"))):
    enforce_rate_limit(db, request, scope="forward_geocode", identity=str(current_user.id), limit=5, window_seconds=3600, block_seconds=3600)
    try:
        return forward_geocode(payload.address)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except GeocodingUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/requests/{request_id}/classify")
def classify_saved_request(request_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    relief_request = db.query(ReliefRequest).filter(ReliefRequest.id == request_id).first()
    if relief_request is None:
        raise HTTPException(status_code=404, detail="Relief request not found")
    if current_user.role.upper() == "CITIZEN":
        citizen = db.query(Citizen).filter(Citizen.user_id == current_user.id).first()
        if citizen is None or citizen.id != relief_request.citizen_id:
            raise HTTPException(status_code=404, detail="Relief request not found")
    elif current_user.role.upper() not in {"ADMIN", "RELIEF_COORDINATOR"}:
        raise HTTPException(status_code=403, detail="You cannot classify another person's incident location")
    disaster = db.get(DisasterEvent, relief_request.disaster_id)
    outcome, reason, result = disaster_eligibility(db, disaster, {
        "latitude": relief_request.latitude, "longitude": relief_request.longitude,
        "accuracy_m": relief_request.location_accuracy_m,
        "captured_at": relief_request.location_captured_at,
        "source": relief_request.location_source,
        "confirmed": relief_request.location_confirmed,
        "state": relief_request.state, "district": relief_request.district,
        "city": relief_request.city, "mandal": relief_request.mandal,
        "village": relief_request.village, "ward": relief_request.ward,
        "locality": relief_request.locality, "postal_code": relief_request.postal_code,
    }, category=(relief_request.assistance_type[0] if isinstance(relief_request.assistance_type, list) and relief_request.assistance_type else None),
       require_fresh_capture=False)
    relief_request.location_zone = result.zone
    relief_request.location_distance_km = result.distance_km
    relief_request.location_config_version = result.config_version
    relief_request.location_classified_at = result.classified_at
    relief_request.location_uncertain = result.uncertain
    record_location_history(db, disaster=disaster, result=result, source=relief_request.location_source, request_id=relief_request.id)
    db.commit()
    return {
        "disaster_reference_id": disaster.public_reference_id,
        "distance_km": result.distance_km, "zone": result.zone,
        "classified_at": result.classified_at,
        "location_accuracy_m": result.accuracy_m,
        "config_version": result.config_version,
        "confidence": result.confidence,
        "uncertainty_indicator": result.uncertain,
        "uncertainty_reason": result.reason,
        "eligibility": outcome, "eligibility_reason": reason,
    }


@router.post(
    "/analyze/{request_id}",
    response_model=LocationResult,
)
def analyze_location(
    request_id: int,
    shelter_limit: int = Query(default=5, ge=1, le=50),
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    ),
):
    # Confirm the relief request exists.
    relief_request = db.get(ReliefRequest, request_id)

    if relief_request is None:
        raise HTTPException(
            status_code=404,
            detail="Relief request not found",
        )

    workflow_id = f"location-{uuid4().hex}"

    # Record only non-sensitive execution metadata.
    agent_run = create_agent_run_record(
        db=db,
        workflow_id=workflow_id,
        agent_name="LOCATION_AGENT",
        request_id=request_id,
        input_data=None,
    )

    try:
        workflow = build_location_workflow(db)

        state = workflow.invoke({
            "request_id": request_id,
            "shelter_limit": shelter_limit,
            "location_result": None,
        })

        result = LocationResult.model_validate(
            state["location_result"]
        )

        # Do not store GPS coordinates or shelter locations
        # in the agent execution log.
        complete_agent_run_record(
            db=db,
            agent_run_id=agent_run.id,
            output_data=None,
            execution_status="COMPLETED",
        )

        return result

    except Exception:
        # Attempt to record a failed execution.
        db.rollback()

        try:
            complete_agent_run_record(
                db=db,
                agent_run_id=agent_run.id,
                output_data=None,
                execution_status="FAILED",
            )
        except Exception:
            db.rollback()

        raise HTTPException(
            status_code=500,
            detail="Location analysis failed",
        )
