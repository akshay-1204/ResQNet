from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response, status
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
from sqlalchemy import func, text

from app.database.db import get_db
from app.models.models import (
    ReliefRequest,
    Citizen,
    DisasterEvent,
    Allocation,
    ApprovalRequest,
    User, FraudReview, IdentityVerification, ReliefRequestStatusHistory, AuditLog, Assignment, AllocationItem, DeliveryConfirmation
)
from app.schemas.relief import (
    ReliefRequestCreate,
    ReliefRequestUpdate,
    ReliefRequestStatusUpdate,
    ReliefRequestPriorityUpdate,
    ReliefRequestResponse, FraudReviewUpdate
)
from app.schemas.allocation import AllocationResponse
from app.core.dependencies import require_roles
from app.services.notification_service import (
    record_request_received_notification,
)
from app.services.disaster_operations import disaster_eligibility, classify_for_disaster, record_location_history
from app.services.relief_requests import (
    triage_request, fraud_signals, payload_digest, payload_digest_matches,
    payload_digest_candidates, idempotency_digest, idempotency_digest_candidates,
    record_status_transition,
)
from app.services.auth_service import enforce_rate_limit

router = APIRouter(
    prefix="/relief-requests",
    tags=["Relief Requests"]
)


@router.get("/by-reference/{public_reference_id}/fulfillment")
def get_my_fulfillment_progress(public_reference_id: str, db: Session = Depends(get_db), current_user: User = Depends(require_roles("CITIZEN"))):
    citizen = get_citizen_profile(db, current_user.id)
    request = db.query(ReliefRequest).filter(ReliefRequest.public_reference_id == public_reference_id,
        ReliefRequest.citizen_id == citizen.id).first()
    if not request:
        raise HTTPException(status_code=404, detail="Relief request not found")
    allocations = db.query(Allocation).filter_by(request_id=request.id).order_by(Allocation.id).all()
    fulfillment = []
    for allocation in allocations:
        assignment = db.query(Assignment).filter_by(allocation_id=allocation.id).first()
        items = db.query(AllocationItem).filter_by(allocation_id=allocation.id).all()
        fulfillment.append({"allocation_reference": allocation.public_reference_id,
            "assignment_reference": assignment.public_reference_id if assignment else None,
            "assignment_status": assignment.status if assignment else None,
            "resources": [{"resource_id": item.resource_id, "approved_quantity": item.quantity,
                "dispatched_quantity": item.dispatched_quantity, "delivered_quantity": item.delivered_quantity,
                "returned_quantity": item.returned_quantity,
                "remaining_quantity": item.quantity-item.delivered_quantity-item.returned_quantity} for item in items]})
    return {"request_reference": request.public_reference_id, "status": request.status,
        "priority": request.priority, "zone": request.location_zone, "fulfillment": fulfillment}


# Helper: Find the citizen profile of the logged-in user.
def get_citizen_profile(db: Session, user_id: int):
    citizen = db.query(Citizen).filter(
        Citizen.user_id == user_id
    ).first()

    if not citizen:
        raise HTTPException(
            status_code=404,
            detail="Citizen profile not found. Create your citizen profile first."
        )

    return citizen


# 1. Create a relief request
@router.post(
    "/",
    response_model=ReliefRequestResponse,
    status_code=status.HTTP_201_CREATED
)
def create_relief_request(
    payload: ReliefRequestCreate,
    request: Request,
    response: Response,
    idempotency_key: str = Header(..., alias="Idempotency-Key", min_length=16, max_length=128),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("CITIZEN"))
):
    citizen = get_citizen_profile(db, current_user.id)
    enforce_rate_limit(db, request, scope="relief_request_submit", identity=str(current_user.id), limit=12, window_seconds=3600, block_seconds=3600)
    if len(idempotency_key.strip()) < 16:
        raise HTTPException(status_code=422, detail="Idempotency-Key must contain at least 16 characters")
    payload_for_digest = payload.model_dump(mode="json")
    digest = payload_digest(payload_for_digest)
    key_digest = idempotency_digest(idempotency_key)
    key_digests = idempotency_digest_candidates(idempotency_key)
    if key_digest:
        existing = db.query(ReliefRequest).filter(ReliefRequest.citizen_id == citizen.id,
            ReliefRequest.idempotency_key.in_(key_digests)).first()
        if existing:
            if not payload_digest_matches(payload_for_digest, existing.idempotency_payload_digest):
                raise HTTPException(status_code=409, detail="Idempotency key was already used for a different request")
            response.status_code = status.HTTP_200_OK
            return existing

    disaster = db.query(DisasterEvent).filter(DisasterEvent.id == payload.disaster_id).with_for_update().first()
    if disaster is None:
        raise HTTPException(status_code=404, detail="Disaster event not found")
    location_data = {
        "latitude": payload.latitude, "longitude": payload.longitude,
        "accuracy_m": payload.location_accuracy_m, "captured_at": payload.location_captured_at,
        "source": payload.location_source, "confirmed": payload.location_confirmed,
        "state": payload.state, "district": payload.district, "city": payload.city,
        "mandal": payload.mandal, "village": payload.village, "ward": payload.ward,
        "locality": payload.locality, "postal_code": payload.postal_code,
    }
    outcome, reason, classification = disaster_eligibility(db, disaster, location_data, payload.assistance_type)
    if outcome != "ELIGIBLE":
        raise HTTPException(status_code=409 if outcome in {"DISASTER_INACTIVE", "DISASTER_CLOSED", "CATEGORY_NOT_SUPPORTED"} else 422,
                            detail={"code": outcome, "message": reason, "emergency_report_available": True})
    priority, priority_reasons = triage_request(
        description=payload.description, assistance=payload.assistance_type,
        people_count=payload.people_count, vulnerable_people=payload.vulnerable_people,
        zone=classification.zone, urgent_requirements=payload.urgent_requirements,
    )
    relief_request = ReliefRequest(
        citizen_id=citizen.id, disaster_id=disaster.id, description=payload.description.strip(),
        original_description=payload.description.strip(),
        contact_phone=current_user.phone,
        location=payload.location.strip(), latitude=payload.latitude, longitude=payload.longitude,
        location_accuracy_m=payload.location_accuracy_m, location_source=payload.location_source,
        location_confirmed=payload.location_confirmed, location_captured_at=payload.location_captured_at,
        state=payload.state, district=payload.district, city=payload.city, mandal=payload.mandal,
        village=payload.village, ward=payload.ward, colony=payload.colony, locality=payload.locality,
        postal_code=payload.postal_code, people_count=payload.people_count,
        adults_count=payload.adults_count, children_count=payload.children_count,
        vulnerable_people=payload.vulnerable_people, resource_requirements=payload.resource_requirements,
        urgent_requirements=payload.urgent_requirements,
        preferred_language=payload.preferred_language, assistance_type=payload.assistance_type,
        idempotency_key=key_digest, idempotency_payload_digest=digest if key_digest else None,
        priority=priority, priority_reasons=priority_reasons, status="SUBMITTED",
        location_zone=classification.zone, location_distance_km=classification.distance_km,
        location_config_version=classification.config_version, location_classified_at=classification.classified_at,
        location_uncertain=classification.uncertain, submitted_location_zone=classification.zone,
        submitted_location_distance_km=classification.distance_km,
        submitted_location_config_version=classification.config_version,
        submitted_location_classified_at=classification.classified_at,
    )
    try:
        db.add(relief_request)
        db.flush()
        db.add(ReliefRequestStatusHistory(request_id=relief_request.id, prior_status=None,
            new_status="SUBMITTED", changed_by=current_user.id,
            note="Citizen submitted request; awaiting authorized processing."))
        identity_verified = db.query(IdentityVerification.id).filter(
            IdentityVerification.user_id == current_user.id, IdentityVerification.status == "VERIFIED",
            IdentityVerification.is_mock.is_(False)).first() is not None
        risk_score, reason_codes = fraud_signals(db, relief_request, identity_verified=identity_verified)
        if reason_codes:
            db.add(FraudReview(request_id=relief_request.id, risk_score=risk_score,
                               reason_codes=reason_codes, status="PENDING"))
        record_request_received_notification(
            db, user_id=current_user.id, request_id=relief_request.id,
        )
        record_location_history(db, disaster=disaster, result=classification,
                                source=relief_request.location_source, request_id=relief_request.id)
        db.commit()
        db.refresh(relief_request)
    except IntegrityError:
        db.rollback()
        if key_digest:
            existing = db.query(ReliefRequest).filter(ReliefRequest.citizen_id == citizen.id,
                ReliefRequest.idempotency_key.in_(key_digests)).first()
            if existing:
                if not payload_digest_matches(payload_for_digest, existing.idempotency_payload_digest):
                    raise HTTPException(status_code=409, detail="Idempotency key was already used for a different request")
                response.status_code = status.HTTP_200_OK
                return existing
        raise HTTPException(status_code=409, detail="Request conflicts with an existing operation")
    except Exception:
        db.rollback()
        raise

    return relief_request



# 2. Get all relief requests (Admin / Relief Coordinator)
@router.get(
    "/",
    response_model=list[ReliefRequestResponse]
)
def get_all_relief_requests(
    disaster_id: int | None = None,
    zone: str | None = Query(default=None, pattern="^(RED|YELLOW|GREEN|OUTSIDE|UNKNOWN)$"),
    priority: str | None = Query(default=None, pattern="^(CRITICAL|HIGH|MEDIUM|LOW)$"),
    request_status: str | None = Query(default=None, alias="status", max_length=30),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    )
):
    query = db.query(ReliefRequest)
    if disaster_id is not None:
        query = query.filter(ReliefRequest.disaster_id == disaster_id)
    if zone:
        query = query.filter(ReliefRequest.location_zone == zone)
    if priority:
        query = query.filter(ReliefRequest.priority == priority)
    if request_status:
        query = query.filter(ReliefRequest.status == request_status.upper())
    return query.order_by(ReliefRequest.created_at.desc()).offset(offset).limit(limit).all()


# 3. Get my relief requests
# Keep this route before /{request_id}.
@router.get(
    "/my-requests",
    response_model=list[ReliefRequestResponse]
)
def get_my_relief_requests(
    disaster_id: int | None = None,
    request_status: str | None = Query(default=None, alias="status", max_length=30),
    priority: str | None = Query(default=None, pattern="^(CRITICAL|HIGH|MEDIUM|LOW)$"),
    sort: str = Query(default="newest", pattern="^(newest|oldest)$"),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("CITIZEN"))
):
    citizen = get_citizen_profile(db, current_user.id)

    query = db.query(ReliefRequest).filter(ReliefRequest.citizen_id == citizen.id)
    if disaster_id is not None:
        query = query.filter(ReliefRequest.disaster_id == disaster_id)
    if request_status:
        query = query.filter(ReliefRequest.status == request_status.upper())
    if priority:
        query = query.filter(ReliefRequest.priority == priority)
    order = ReliefRequest.created_at.asc() if sort == "oldest" else ReliefRequest.created_at.desc()
    return query.order_by(order).offset(offset).limit(limit).all()


@router.get("/reference/{public_reference_id}", response_model=ReliefRequestResponse)
def get_my_request_by_public_reference(
    public_reference_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("CITIZEN")),
):
    citizen = get_citizen_profile(db, current_user.id)
    row = db.query(ReliefRequest).filter(
        ReliefRequest.public_reference_id == public_reference_id,
        ReliefRequest.citizen_id == citizen.id,
    ).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Relief request not found")
    return row


@router.get("/reference/{public_reference_id}/history")
def get_my_request_history(
    public_reference_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("CITIZEN")),
):
    citizen = get_citizen_profile(db, current_user.id)
    row = db.query(ReliefRequest).filter(
        ReliefRequest.public_reference_id == public_reference_id,
        ReliefRequest.citizen_id == citizen.id,
    ).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Relief request not found")
    history = db.query(ReliefRequestStatusHistory).filter(
        ReliefRequestStatusHistory.request_id == row.id,
    ).order_by(ReliefRequestStatusHistory.created_at.asc()).all()
    return [{"status": item.new_status, "changed_at": item.created_at} for item in history]


@router.get("/reference/{public_reference_id}/fulfillment")
def get_my_request_fulfillment(
    public_reference_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("CITIZEN")),
):
    citizen = get_citizen_profile(db, current_user.id)
    row = db.query(ReliefRequest).filter(
        ReliefRequest.public_reference_id == public_reference_id,
        ReliefRequest.citizen_id == citizen.id,
    ).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Relief request not found")
    allocations = db.query(Allocation).filter(Allocation.request_id == row.id).order_by(Allocation.created_at.asc()).all()
    result = []
    for item in allocations:
        assignment = db.query(Assignment).filter_by(allocation_id=item.id).first()
        allocation_items = db.query(AllocationItem).filter_by(allocation_id=item.id).order_by(AllocationItem.id).all()
        result.append({
            "allocation_reference_id": item.public_reference_id,
            "status": item.status,
            "created_at": item.created_at,
            "assignment_id": assignment.id if assignment else None,
            "assignment_reference_id": assignment.public_reference_id if assignment else None,
            "assignment_status": assignment.status if assignment else None,
            "items": [{"id": line.id, "quantity": line.quantity,
                       "dispatched_quantity": line.dispatched_quantity,
                       "delivered_quantity": line.delivered_quantity,
                       "remaining_delivery": max(0, line.dispatched_quantity - line.delivered_quantity)}
                      for line in allocation_items],
        })
    return result


@router.post("/reference/{public_reference_id}/cancel")
def cancel_my_request_by_reference(
    public_reference_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("CITIZEN")),
):
    citizen = get_citizen_profile(db, current_user.id)
    row = db.query(ReliefRequest).filter(
        ReliefRequest.public_reference_id == public_reference_id,
        ReliefRequest.citizen_id == citizen.id,
    ).with_for_update().first()
    if row is None:
        raise HTTPException(status_code=404, detail="Relief request not found")
    if row.status not in {"SUBMITTED", "PENDING"}:
        raise HTTPException(status_code=409, detail="This request can no longer be cancelled by the citizen")
    if db.query(Allocation.id).filter(Allocation.request_id == row.id).first() or db.query(ApprovalRequest.id).filter(ApprovalRequest.request_id == row.id).first():
        raise HTTPException(status_code=409, detail="This request already has an approval or allocation record")
    record_status_transition(db, row, target="CANCELLED", actor_id=current_user.id,
                             reason="Citizen cancelled the pending request.")
    db.commit()
    return {"public_reference_id": row.public_reference_id, "status": row.status}


@router.get("/admin/fraud-reviews")
def get_fraud_review_queue(
    disaster_id: int | None = None,
    review_status: str = Query(default="PENDING", max_length=30),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("ADMIN")),
):
    query = db.query(FraudReview, ReliefRequest).join(ReliefRequest, ReliefRequest.id == FraudReview.request_id)
    query = query.filter(FraudReview.status == review_status.upper())
    if disaster_id is not None:
        query = query.filter(ReliefRequest.disaster_id == disaster_id)
    rows = query.order_by(FraudReview.created_at.asc()).offset(offset).limit(limit).all()
    return [{
        "review_id": review.id, "request_id": request.id, "request_reference": request.public_reference_id,
        "disaster_id": request.disaster_id, "status": review.status,
        "risk_score": review.risk_score, "reason_codes": review.reason_codes,
        "priority": request.priority, "zone": request.location_zone,
        "created_at": review.created_at,
    } for review, request in rows]


@router.get("/admin/summary")
def get_relief_request_summary(
    disaster_id: int | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("ADMIN", "RELIEF_COORDINATOR")),
):
    query = db.query(ReliefRequest)
    if disaster_id is not None:
        query = query.filter(ReliefRequest.disaster_id == disaster_id)
    rows = query.with_entities(
        ReliefRequest.location_zone, ReliefRequest.priority,
        ReliefRequest.status, func.count(ReliefRequest.id),
    ).group_by(ReliefRequest.location_zone, ReliefRequest.priority, ReliefRequest.status).all()
    category_query = text("""
        SELECT category.value AS category, count(*) AS request_count
        FROM relief_requests
        CROSS JOIN LATERAL json_array_elements_text(relief_requests.assistance_type) AS category(value)
        WHERE (CAST(:disaster_id AS BIGINT) IS NULL OR relief_requests.disaster_id = CAST(:disaster_id AS BIGINT))
        GROUP BY category.value
        ORDER BY category.value
    """)
    categories = db.execute(category_query, {"disaster_id": disaster_id}).all()
    return {
        "by_zone_priority_status": [
            {"zone": zone, "priority": priority, "status": state, "count": count}
            for zone, priority, state, count in rows
        ],
        "by_category": [{"category": category, "count": count} for category, count in categories],
    }


@router.get("/admin/{request_id}/related")
def get_related_request_signals(
    request_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("ADMIN")),
):
    row = db.query(ReliefRequest).filter(ReliefRequest.id == request_id).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Relief request not found")
    from app.services.relief_requests import normalize_description
    words = set(normalize_description(row.description).split())
    candidates = db.query(ReliefRequest).filter(
        ReliefRequest.disaster_id == row.disaster_id,
        ReliefRequest.id != row.id,
    ).order_by(ReliefRequest.created_at.desc()).limit(200).all()
    related = []
    for item in candidates:
        other = set(normalize_description(item.description).split())
        similarity = len(words & other) / len(words | other) if words and other else 0.0
        if similarity >= 0.55 and set(item.assistance_type or []) == set(row.assistance_type or []):
            related.append({"public_reference_id": item.public_reference_id,
                            "status": item.status, "priority": item.priority,
                            "zone": item.location_zone, "text_similarity_signal": round(similarity, 3)})
    return {"request_reference_id": row.public_reference_id, "review_signal_only": True,
            "related_requests": related}


@router.get("/admin/{request_id}/history")
def get_admin_request_history(
    request_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("ADMIN", "RELIEF_COORDINATOR")),
):
    row = db.query(ReliefRequest).filter(ReliefRequest.id == request_id).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Relief request not found")
    history = db.query(ReliefRequestStatusHistory).filter(
        ReliefRequestStatusHistory.request_id == request_id,
    ).order_by(ReliefRequestStatusHistory.created_at.asc()).all()
    return [{"prior_status": item.prior_status, "status": item.new_status,
             "actor_id": item.changed_by, "changed_at": item.created_at,
             "reason": item.note} for item in history]


@router.patch("/admin/fraud-reviews/{review_id}")
def review_fraud_case(
    review_id: int,
    payload: FraudReviewUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("ADMIN")),
):
    review = db.query(FraudReview).filter(FraudReview.id == review_id).with_for_update().first()
    if review is None:
        raise HTTPException(status_code=404, detail="Fraud review not found")
    review.status = payload.status
    review.reviewer_remarks = payload.remarks.strip()
    review.reviewed_by = current_user.id
    review.reviewed_at = datetime.now(timezone.utc)
    request_row = db.query(ReliefRequest).filter(ReliefRequest.id == review.request_id).first()
    db.add(AuditLog(user_id=current_user.id, action="FRAUD_REVIEW_RECORDED",
        entity_type="RELIEF_REQUEST", entity_id=review.request_id,
        description=f"{request_row.public_reference_id}: fraud case {payload.status}"))
    db.commit()
    return {"status": review.status, "reviewed_at": review.reviewed_at}


# 4. Get a relief request by ID
@router.get(
    "/{request_id}",
    response_model=ReliefRequestResponse
)
def get_relief_request_by_id(
    request_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles(
            "ADMIN", "RELIEF_COORDINATOR", "CITIZEN"
        )
    )
):
    relief_request = db.query(ReliefRequest).filter(
        ReliefRequest.id == request_id
    ).first()

    if not relief_request:
        raise HTTPException(
            status_code=404,
            detail="Relief request not found"
        )

    if current_user.role.upper() == "CITIZEN":
        citizen = get_citizen_profile(db, current_user.id)

        if relief_request.citizen_id != citizen.id:
            raise HTTPException(
                status_code=404,
                detail="You can view only your own relief requests"
            )

    return relief_request


# 5. Update my relief request
@router.put(
    "/{request_id}",
    response_model=ReliefRequestResponse
)
def update_relief_request(
    request_id: int,
    payload: ReliefRequestUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("CITIZEN"))
):
    citizen = get_citizen_profile(db, current_user.id)

    relief_request = db.query(ReliefRequest).filter(
        ReliefRequest.id == request_id,
        ReliefRequest.citizen_id == citizen.id
    ).with_for_update().first()

    if not relief_request:
        raise HTTPException(
            status_code=404,
            detail="Relief request not found"
        )

    if relief_request.status not in {"PENDING", "SUBMITTED"}:
        raise HTTPException(
            status_code=409,
            detail="Only pending relief requests can be edited"
        )

    
    update_data = payload.model_dump(
        exclude_unset=True,
        exclude_none=True
    )

    # Validate the final GPS coordinate pair
    new_latitude = update_data.get(
        "latitude", relief_request.latitude
    )
    new_longitude = update_data.get(
        "longitude", relief_request.longitude
    )

    if (new_latitude is None) != (new_longitude is None):
        raise HTTPException(
            status_code=422,
            detail="Latitude and longitude must be provided together"
        )

    # Apply validated updates
    for field, value in update_data.items():
        setattr(relief_request, field, value)

    location_fields = {"location", "latitude", "longitude", "location_source", "location_captured_at",
                       "state", "district", "city", "mandal", "village", "ward", "locality", "postal_code",
                       "location_accuracy_m", "location_confirmed"}
    location_changed = bool(location_fields & update_data.keys())
    if location_changed:
        relief_request.location_confirmed = bool(update_data.get("location_confirmed", False))

    if location_changed or "assistance_type" in update_data:
        disaster = db.query(DisasterEvent).filter(DisasterEvent.id == relief_request.disaster_id).first()
        address = {name: getattr(relief_request, name) for name in (
            "state", "district", "city", "mandal", "village", "ward", "locality", "postal_code")}
        location_data = {
            **address, "latitude": relief_request.latitude, "longitude": relief_request.longitude,
            "accuracy_m": relief_request.location_accuracy_m,
            "captured_at": relief_request.location_captured_at,
            "source": relief_request.location_source, "confirmed": relief_request.location_confirmed,
        }
        outcome, reason, classification = disaster_eligibility(
            db, disaster, location_data, relief_request.assistance_type or [])
        if outcome != "ELIGIBLE":
            db.rollback()
            raise HTTPException(status_code=422, detail={"code": outcome, "message": reason,
                                                         "emergency_report_available": True})
        relief_request.location_zone = classification.zone
        relief_request.location_distance_km = classification.distance_km
        relief_request.location_config_version = classification.config_version
        relief_request.location_classified_at = classification.classified_at
        relief_request.location_uncertain = classification.uncertain
        if (location_changed or classification.config_version != relief_request.location_config_version
                or classification.zone != relief_request.location_zone
                or classification.distance_km != relief_request.location_distance_km):
            record_location_history(db, disaster=disaster, result=classification,
                                    source=relief_request.location_source, request_id=relief_request.id)

    if relief_request.priority_overridden_by is None and ({"description", "assistance_type", "people_count", "vulnerable_people", "latitude", "longitude", "location"} & update_data.keys()):
        relief_request.priority, relief_request.priority_reasons = triage_request(
            description=relief_request.description,
            assistance=relief_request.assistance_type or [],
            people_count=relief_request.people_count,
            vulnerable_people=relief_request.vulnerable_people or [],
            zone=relief_request.location_zone,
            urgent_requirements=relief_request.urgent_requirements or [],
        )

    try:
        db.commit()
        db.refresh(relief_request)
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=400,
            detail="Could not update relief request"
        )

    return relief_request



# 6. Update relief request status (Admin / Coordinator)
@router.patch(
    "/{request_id}/status",
    response_model=ReliefRequestResponse
)
def update_relief_request_status(
    request_id: int,
    payload: ReliefRequestStatusUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    )
):
    relief_request = db.query(ReliefRequest).filter(
        ReliefRequest.id == request_id
    ).with_for_update().first()

    if not relief_request:
        raise HTTPException(
            status_code=404,
            detail="Relief request not found"
        )

    # Protected transitions require dedicated workflows.
    protected_statuses = {
        "APPROVED",
        "ALLOCATED",
        "COMPLETED",
    }

    if payload.status.upper() in protected_statuses:
        raise HTTPException(
            status_code=409,
            detail=(
                "This status requires a verified approval "
                "or allocation workflow"
            ),
        )

    try:
        record_status_transition(db, relief_request, target=payload.status,
                                 actor_id=current_user.id, reason=payload.reason)
        db.add(AuditLog(user_id=current_user.id, action="RELIEF_REQUEST_STATUS_CHANGED",
                        entity_type="RELIEF_REQUEST", entity_id=relief_request.id,
                        description=f"{relief_request.public_reference_id}: {payload.status}"))
        db.commit()
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    db.refresh(relief_request)

    return relief_request
    
# 7. Update relief request priority (Admin / Coordinator)
@router.patch(
    "/{request_id}/priority",
    response_model=ReliefRequestResponse
)
def update_relief_request_priority(
    request_id: int,
    payload: ReliefRequestPriorityUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN")
    )
):
    relief_request = db.query(ReliefRequest).filter(
        ReliefRequest.id == request_id
    ).with_for_update().first()

    if not relief_request:
        raise HTTPException(
            status_code=404,
            detail="Relief request not found"
        )

    previous_priority = relief_request.priority
    relief_request.priority = payload.priority
    relief_request.priority_overridden_by = current_user.id
    relief_request.priority_override_reason = payload.justification.strip()
    relief_request.priority_reasons = ["ADMINISTRATOR_OVERRIDE"]
    db.add(AuditLog(user_id=current_user.id, action="RELIEF_PRIORITY_OVERRIDDEN",
                    entity_type="RELIEF_REQUEST", entity_id=relief_request.id,
                    description=f"{relief_request.public_reference_id}: {previous_priority} to {payload.priority}"))
    db.commit()
    db.refresh(relief_request)

    return relief_request


# 8. Get allocations associated with a relief request
@router.get(
    "/{request_id}/allocations",
    response_model=list[AllocationResponse]
)
def get_request_allocations(
    request_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    )
):
    relief_request = db.query(ReliefRequest).filter(
        ReliefRequest.id == request_id
    ).first()

    if not relief_request:
        raise HTTPException(
            status_code=404,
            detail="Relief request not found"
        )

    return db.query(Allocation).filter(
        Allocation.request_id == request_id
    ).all()


# 9. Delete my pending relief request
@router.delete("/{request_id}")
def delete_relief_request(
    request_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("CITIZEN"))
):
    citizen = get_citizen_profile(db, current_user.id)

    relief_request = db.query(ReliefRequest).filter(
        ReliefRequest.id == request_id,
        ReliefRequest.citizen_id == citizen.id
    ).with_for_update().first()

    if not relief_request:
        raise HTTPException(
            status_code=404,
            detail="Relief request not found"
        )

    if relief_request.status not in {"PENDING", "SUBMITTED"}:
        raise HTTPException(
            status_code=409,
            detail="Only pending relief requests can be deleted"
        )

    existing_allocation = db.query(Allocation).filter(
        Allocation.request_id == request_id
    ).first()

    existing_approval = db.query(ApprovalRequest).filter(
        ApprovalRequest.request_id == request_id
    ).first()

    if existing_allocation or existing_approval:
        raise HTTPException(
            status_code=409,
            detail="Cannot delete a relief request that has allocations or approval records"
        )

    try:
        record_status_transition(db, relief_request, target="CANCELLED",
                                 actor_id=current_user.id, reason="Citizen cancelled the pending request.")
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    db.commit()
    return {"message": "Relief request cancelled", "public_reference_id": relief_request.public_reference_id, "status": relief_request.status}


