from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from app.database.db import get_db
from app.core.dependencies import require_roles
from app.models.models import AgentRun, ApprovalRequest, ReliefRequest, User, Vehicle
from app.models.models import Citizen
from app.api.routes.approvals import create_approval_request
from app.ai.workflows.approval_checkpoint_service import allocation_recommendation_plan
from app.schemas.approval import ApprovalRequestCreate, ApprovalRequestResponse

from app.schemas.supervisor_agent import (
    SupervisorAgentInput,
    SupervisorProposalInput,
    SupervisorAgentResult,
)
from app.schemas.intake import IntakeResult

from app.ai.agents.supervisor_agent import (
    analyze_supervisor_request,
)
from app.ai.agents.intake_agent import analyze_emergency_request
from app.services.relief_requests import append_authorized_workflow_status
from app.core.safe_diagnostics import supervisor_failure_record
import logging


router = APIRouter(
    prefix="/ai/supervisor",
    tags=["AI Supervisor"],
)
logger = logging.getLogger(__name__)


def _has_actionable_recommendation(allocation, *, vehicle_selected: bool) -> bool:
    """A responder alone cannot make an unavailable resource request actionable."""
    if allocation.shelter is not None or vehicle_selected:
        return True
    if any(item.proposed_quantity > 0 for item in allocation.resources):
        return True
    if allocation.fulfillment_status == "UNAVAILABLE":
        return False
    return allocation.volunteer is not None


def _log_supervisor_failure(details: dict[str, str]) -> None:
    logger.error(
        "Supervisor workflow failure category=%s stage=%s specialist_agent=%s exception_class=%s http_status=%s failure_location=%s correlation_reference=%s",
        details["failure_category"], details["failure_stage"],
        details.get("specialist_agent", "UNKNOWN"), details.get("exception_class", "OtherError"),
        details.get("http_status", ""),
        details.get("failure_location", "unavailable"),
        details["correlation_reference"],
    )


def _persist_supervisor_failure(db, relief_request, current_user, details: dict[str, str]) -> None:
    """Persist bounded failure metadata and the existing manual-review fallback."""
    try:
        run = db.query(AgentRun).filter_by(workflow_id=details["correlation_reference"]).with_for_update().one_or_none()
        if run is None:
            return
        run.execution_status = "FAILED"
        run.output_data = {"failure_code": "ANALYSIS_UNAVAILABLE", **details}
        run.completed_at = datetime.now(timezone.utc)
        if relief_request.status != "MANUAL_REVIEW":
            previous_status = relief_request.status
            relief_request.status = "MANUAL_REVIEW"
            append_authorized_workflow_status(
                db, relief_request, previous_status=previous_status,
                new_status="MANUAL_REVIEW", actor_id=current_user.id,
                operation="Supervisor failure fallback",
            )
        db.commit()
    except Exception as persist_exc:
        db.rollback()
        persistence_details = supervisor_failure_record(
            persist_exc, stage="FAILURE_FINALIZATION",
            correlation_reference=details["correlation_reference"],
        )
        _log_supervisor_failure(persistence_details)


@router.post("/proposals", response_model=ApprovalRequestResponse, status_code=201)
def create_supervisor_proposal(
    payload: SupervisorProposalInput,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("ADMIN", "RELIEF_COORDINATOR")),
):
    """Persist a server-generated allocation recommendation for human review."""
    relief_request = db.query(ReliefRequest).filter_by(id=payload.request_id).with_for_update().first()
    if relief_request is None:
        raise HTTPException(status_code=404, detail="Relief request not found")
    if relief_request.status not in {"SUBMITTED", "PENDING", "PENDING_ANALYSIS", "MANUAL_REVIEW", "UNDER_REVIEW"}:
        raise HTTPException(status_code=409, detail="Relief request is not available for a new proposal")
    if db.query(ApprovalRequest.id).filter(
        ApprovalRequest.request_id == payload.request_id,
        ApprovalRequest.approval_type == "ALLOCATION",
        ApprovalRequest.decision.in_(["PENDING", "APPROVED"]),
    ).first():
        raise HTTPException(status_code=409, detail="An active allocation proposal already exists")

    if payload.reviewer_id is not None:
        reviewer = db.get(User, payload.reviewer_id)
        if reviewer is None or not reviewer.is_active or reviewer.role != "ADMIN":
            raise HTTPException(status_code=422, detail="Reviewer must be an active administrator")

    if payload.vehicle_id is not None:
        vehicle = db.get(Vehicle, payload.vehicle_id)
        if vehicle is None or vehicle.availability_status != "AVAILABLE":
            raise HTTPException(status_code=409, detail="Selected vehicle is not available")

    workflow_id = f"supervisor-{uuid4().hex}"
    proposal_source = db.info.pop("proposal_source", "SUPERVISOR")
    run = AgentRun(
        workflow_id=workflow_id, agent_name="SUPERVISOR", request_id=payload.request_id,
        execution_status="RUNNING",
        input_data={"initiated_by_user_id": current_user.id,
                    "reviewer_id": payload.reviewer_id,
                    "vehicle_id": payload.vehicle_id,
                    "vehicle_cargo_weight_kg": payload.vehicle_cargo_weight_kg,
                    "proposal_source": proposal_source,
                    "expires_at": (datetime.now(timezone.utc) + timedelta(hours=payload.review_timeout_hours)).isoformat()},
    )
    db.add(run)
    try:
        db.commit()  # Persist the execution record before any optional AI call.
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="A Supervisor analysis is already running for this request") from exc
    except Exception as exc:
        db.rollback()
        details = supervisor_failure_record(
            exc, stage="EXECUTION_RECORD_PERSISTENCE", correlation_reference=workflow_id,
        )
        _log_supervisor_failure(details)
        raise HTTPException(status_code=503, detail="Supervisor analysis unavailable; request retained for manual review") from None

    stage = "INTAKE_PROCESSING"
    try:
        citizen = db.get(Citizen, relief_request.citizen_id)
        citizen_user = db.get(User, citizen.user_id) if citizen else None
        private_values = [
            relief_request.location, relief_request.contact_phone,
            citizen.address if citizen else None,
            citizen.emergency_contact if citizen else None,
            citizen_user.phone if citizen_user else None,
            citizen_user.email if citizen_user else None,
        ]
        if relief_request.latitude is not None and relief_request.longitude is not None:
            private_values.append(f"{relief_request.latitude},{relief_request.longitude}")
        if proposal_source == "ADMIN_MANUAL_FALLBACK":
            # Manual review remains available if NVIDIA is offline. It uses
            # only persisted facts and makes no model-derived claims.
            intake_result = IntakeResult(
                location=None,
                people_count=relief_request.people_count,
                assistance_required=[str(value) for value in (relief_request.assistance_type or [])],
                priority=relief_request.priority,
                missing_information=["location"] if not relief_request.location_confirmed else [],
            )
        else:
            intake_result = analyze_emergency_request(
                relief_request.original_description or relief_request.description,
                private_values=[value for value in private_values if value],
                persisted_people_count=relief_request.people_count,
                persisted_priority=relief_request.priority,
            )
        stage = "SPECIALIST_ANALYSIS"
        result = analyze_supervisor_request(
            db=db, request_id=payload.request_id, current_user=current_user,
            requested_quantities=payload.requested_quantities,
            policy_document_id=payload.policy_document_id,
            policy_question=payload.policy_question,
            workflow_reference=workflow_id,
        )
        if payload.vehicle_id is not None and not any(
            item.get("vehicle_id") == payload.vehicle_id
            for item in result.allocation.vehicle_recommendations
        ):
            raise ValueError("Selected vehicle is not an eligible Batch 7 match for this request")
    except (PermissionError, ValueError) as exc:
        db.rollback()
        details = supervisor_failure_record(exc, stage=stage, correlation_reference=workflow_id)
        _log_supervisor_failure(details)
        _persist_supervisor_failure(db, relief_request, current_user, details)
        if isinstance(exc, PermissionError):
            raise HTTPException(status_code=403, detail="Supervisor access denied") from exc
        raise HTTPException(status_code=503, detail="Supervisor analysis unavailable; request retained for manual review") from None
    except Exception as exc:
        db.rollback()
        details = supervisor_failure_record(exc, stage=stage, correlation_reference=workflow_id)
        _log_supervisor_failure(details)
        _persist_supervisor_failure(db, relief_request, current_user, details)
        raise HTTPException(status_code=503, detail="Supervisor analysis unavailable; request retained for manual review") from None

    allocation = result.allocation
    reservations = [
        {"inventory_id": item.inventory_id, "quantity": item.proposed_quantity}
        for item in allocation.resources
    ]
    if not _has_actionable_recommendation(
        allocation, vehicle_selected=payload.vehicle_id is not None,
    ):
        run = db.query(AgentRun).filter_by(workflow_id=workflow_id).one()
        run.execution_status = "COMPLETED"
        run.output_data = {**result.model_dump(mode="json"), "intake": intake_result.model_dump(mode="json")}
        run.completed_at = datetime.now(timezone.utc)
        db.commit()
        if relief_request.status != "MANUAL_REVIEW":
            previous_status = relief_request.status
            relief_request.status = "MANUAL_REVIEW"
            append_authorized_workflow_status(db, relief_request, previous_status=previous_status,
                new_status="MANUAL_REVIEW", actor_id=current_user.id, operation="No actionable recommendation")
            db.commit()
        raise HTTPException(status_code=409, detail="No actionable allocation was recommended")

    run = db.query(AgentRun).filter_by(workflow_id=workflow_id).with_for_update().one()
    run.execution_status = "COMPLETED"
    run.output_data = {**result.model_dump(mode="json"), "intake": intake_result.model_dump(mode="json")}
    run.completed_at = datetime.now(timezone.utc)
    # SessionLocal disables autoflush. The approval service validates against
    # the persisted completed Supervisor run using a separate ORM query, so
    # flush this state in the same transaction before that query executes.
    db.flush()
    proposed_plan = allocation_recommendation_plan(
        allocation, review_snapshot=run.output_data, workflow_reference=workflow_id,
    )
    if reservations:
        proposed_plan["allocation_details"]["inventory_reservations"] = reservations
    if payload.vehicle_id is not None:
        proposed_plan["allocation_details"]["vehicle_id"] = payload.vehicle_id
        if reservations:
            if payload.vehicle_cargo_weight_kg is None:
                run.execution_status = "FAILED"
                run.output_data = {"failure_code": "VEHICLE_CARGO_WEIGHT_REQUIRED"}
                run.completed_at = datetime.now(timezone.utc)
                db.commit()
                raise HTTPException(status_code=422,
                    detail="A human-verified cargo weight is required when inventory uses a vehicle")
            matched_vehicle = next((item for item in allocation.vehicle_recommendations
                                    if item.get("vehicle_id") == payload.vehicle_id), None)
            capacity = matched_vehicle.get("cargo_capacity_kg") if matched_vehicle else None
            if matched_vehicle is None or capacity is None or payload.vehicle_cargo_weight_kg > capacity:
                run.execution_status = "FAILED"
                run.output_data = {"failure_code": "VEHICLE_CARGO_CAPACITY_INSUFFICIENT"}
                run.completed_at = datetime.now(timezone.utc)
                db.commit()
                raise HTTPException(status_code=422,
                    detail="Declared cargo weight exceeds or lacks a verified vehicle capacity")
            proposed_plan["allocation_details"]["cargo_weight_kg"] = payload.vehicle_cargo_weight_kg
    proposal = ApprovalRequestCreate(
        workflow_id=workflow_id,
        request_id=payload.request_id,
        approval_type="ALLOCATION",
        proposed_plan=proposed_plan,
    )
    try:
        # This function locks the request and commits both records together.
        stage = "APPROVAL_CHECKPOINT_INITIALIZATION"
        return create_approval_request(proposal, db, current_user)
    except HTTPException as exc:
        db.rollback()
        details = supervisor_failure_record(exc, stage="APPROVAL_CHECKPOINT_INITIALIZATION", correlation_reference=workflow_id)
        _log_supervisor_failure(details)
        _persist_supervisor_failure(db, relief_request, current_user, details)
        raise
    except Exception as exc:
        db.rollback()
        details = supervisor_failure_record(exc, stage="APPROVAL_CHECKPOINT_INITIALIZATION", correlation_reference=workflow_id)
        _log_supervisor_failure(details)
        _persist_supervisor_failure(db, relief_request, current_user, details)
        raise HTTPException(status_code=503, detail="Approval workflow is unavailable; request retained for manual review") from None


@router.post("/proposals/manual", response_model=ApprovalRequestResponse, status_code=201)
def create_manual_supervisor_proposal(
    payload: SupervisorProposalInput,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("ADMIN")),
):
    """Administrator fallback using only persisted deterministic agent data."""
    if payload.policy_document_id is not None or payload.policy_question is not None:
        raise HTTPException(status_code=422, detail="Manual fallback does not invoke policy generation")
    db.info["proposal_source"] = "ADMIN_MANUAL_FALLBACK"
    return create_supervisor_proposal(payload, db, current_user)


@router.post(
    "/analyze",
    response_model=SupervisorAgentResult,
    status_code=status.HTTP_200_OK,
)
def analyze_relief_request(
    payload: SupervisorAgentInput,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    ),
):
    """
    Generate consolidated relief recommendations.

    This endpoint does not approve relief requests,
    create allocations, reserve resources, or send emails.

    Only authorized administrators and relief coordinators
    can invoke this workflow.
    """

    relief_request = db.get(
        ReliefRequest,
        payload.request_id,
    )

    if relief_request is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Relief request not found",
        )

    try:
        result = analyze_supervisor_request(
            db=db,
            request_id=payload.request_id,
            current_user=current_user,
            requested_quantities=payload.requested_quantities,
            policy_document_id=payload.policy_document_id,
            policy_question=payload.policy_question,
        )

        return result

    except PermissionError:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Supervisor access denied",
        )

    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Supervisor analysis could not be completed "
                   "with the supplied information",
        )
