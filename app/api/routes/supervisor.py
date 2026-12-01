from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from app.database.db import get_db
from app.core.dependencies import require_roles
from app.models.models import AgentRun, ReliefRequest, User, Vehicle
from app.api.routes.approvals import create_approval_request
from app.schemas.approval import ApprovalRequestCreate, ApprovalRequestResponse

from app.schemas.supervisor_agent import (
    SupervisorAgentInput,
    SupervisorProposalInput,
    SupervisorAgentResult,
)

from app.ai.agents.supervisor_agent import (
    analyze_supervisor_request,
)


router = APIRouter(
    prefix="/ai/supervisor",
    tags=["AI Supervisor"],
)


@router.post("/proposals", response_model=ApprovalRequestResponse, status_code=201)
def create_supervisor_proposal(
    payload: SupervisorProposalInput,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("ADMIN", "RELIEF_COORDINATOR")),
):
    """Persist a server-generated allocation recommendation for human review."""
    if db.get(ReliefRequest, payload.request_id) is None:
        raise HTTPException(status_code=404, detail="Relief request not found")

    if payload.reviewer_id is not None:
        reviewer = db.get(User, payload.reviewer_id)
        if reviewer is None or not reviewer.is_active or reviewer.role not in {"ADMIN", "RELIEF_COORDINATOR"}:
            raise HTTPException(status_code=422, detail="Reviewer must be an active administrator or relief coordinator")

    if payload.vehicle_id is not None:
        vehicle = db.get(Vehicle, payload.vehicle_id)
        if vehicle is None or vehicle.availability_status != "AVAILABLE":
            raise HTTPException(status_code=409, detail="Selected vehicle is not available")

    try:
        result = analyze_supervisor_request(
            db=db, request_id=payload.request_id, current_user=current_user,
            requested_quantities=payload.requested_quantities,
            policy_document_id=payload.policy_document_id,
            policy_question=payload.policy_question,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail="Supervisor access denied") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Supervisor analysis could not be completed") from exc

    allocation = result.allocation
    reservations = [
        {"inventory_id": item.inventory_id, "quantity": item.requested_quantity}
        for item in allocation.resources
    ]
    if not allocation.shelter and not allocation.volunteer and not reservations and payload.vehicle_id is None:
        raise HTTPException(status_code=409, detail="No actionable allocation was recommended")

    details = {"recommendation_summary": allocation.recommendation_summary}
    if reservations:
        details["inventory_reservations"] = reservations
    if payload.vehicle_id is not None:
        details["vehicle_id"] = payload.vehicle_id
    proposal = ApprovalRequestCreate(
        workflow_id=f"supervisor-{uuid4().hex}",
        request_id=payload.request_id,
        approval_type="ALLOCATION",
        proposed_plan={
            "shelter_id": allocation.shelter.shelter_id if allocation.shelter else None,
            "volunteer_id": allocation.volunteer.volunteer_id if allocation.volunteer else None,
            "allocation_details": details,
        },
    )
    db.add(AgentRun(
        workflow_id=proposal.workflow_id, agent_name="SUPERVISOR",
        request_id=payload.request_id, execution_status="COMPLETED",
        input_data={"initiated_by_user_id": current_user.id, "reviewer_id": payload.reviewer_id, "vehicle_id": payload.vehicle_id,
                    "expires_at": (datetime.now(timezone.utc) + timedelta(hours=payload.review_timeout_hours)).isoformat()},
        output_data=result.model_dump(mode="json"),
        completed_at=datetime.now(timezone.utc),
    ))
    try:
        # This function locks the request and commits both records together.
        return create_approval_request(proposal, db, current_user)
    except Exception:
        db.rollback()
        raise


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
