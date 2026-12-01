
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.database.db import get_db
from app.models.models import AgentRun, ApprovalRequest, ReliefRequest, User
from app.ai.workflows.approval_checkpoint_service import (
    allocation_recommendation_plan, get_approval_checkpoint_state,
    resume_approval_checkpoint, start_approval_checkpoint,
)
from app.schemas.allocation_agent import AllocationAgentResult
from app.schemas.approval import (
    ApprovalRequestCreate,
    ApprovalDecisionUpdate,
    ApprovalRequestResponse
)
from app.core.dependencies import require_roles
from app.api.routes.audit_logs import record_audit_log
from app.services.notification_service import create_notification

router = APIRouter(
    prefix="/approvals",
    tags=["Approval Requests"]
)


def supervisor_review_metadata(db: Session, approval: ApprovalRequest) -> tuple[AgentRun | None, dict]:
    runs = db.query(AgentRun).filter_by(
        workflow_id=approval.workflow_id, request_id=approval.request_id,
        agent_name="SUPERVISOR", execution_status="COMPLETED",
    ).limit(2).all()
    if len(runs) > 1:
        raise HTTPException(status_code=409, detail="Ambiguous Supervisor workflow")
    if not runs:
        return None, {}
    metadata = runs[0].input_data
    if metadata is None:
        return runs[0], {}  # Legacy proposals have no deadline or assignment.
    if not isinstance(metadata, dict):
        raise HTTPException(status_code=409, detail="Invalid review metadata")
    return runs[0], metadata


def review_deadline(metadata: dict) -> datetime | None:
    value = metadata.get("expires_at")
    if value is None:
        return None
    try:
        deadline = datetime.fromisoformat(value)
        if deadline.tzinfo is None or deadline.utcoffset() is None:
            raise ValueError("Timezone required")
        return deadline
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=409, detail="Invalid review deadline") from exc


# 1. Create an approval request
@router.post(
    "/",
    response_model=ApprovalRequestResponse,
    status_code=status.HTTP_201_CREATED
)
def create_approval_request(
    payload: ApprovalRequestCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    )
):
    # Lock the relief request to serialize approval proposals.
    relief_request = (
        db.query(ReliefRequest)
        .filter(ReliefRequest.id == payload.request_id)
        .with_for_update()
        .first()
    )

    if relief_request is None:
        raise HTTPException(
            status_code=404,
            detail="Relief request not found"
        )

    if payload.approval_type == "ALLOCATION":

        if relief_request.status not in (
            "PENDING",
            "UNDER_REVIEW",
        ):
            raise HTTPException(
                status_code=409,
                detail=(
                    "Relief request is not eligible "
                    "for a new allocation approval"
                ),
            )

        existing_approval = (
            db.query(ApprovalRequest)
            .filter(
                ApprovalRequest.request_id == payload.request_id,
                ApprovalRequest.approval_type == "ALLOCATION",
                ApprovalRequest.decision.in_(
                    ["PENDING", "APPROVED"]
                ),
            )
            .first()
        )

        if existing_approval is not None:
            raise HTTPException(
                status_code=409,
                detail=(
                    "An active or approved allocation "
                    "proposal already exists for this request"
                ),
            )

    approval_request = ApprovalRequest(
        workflow_id=payload.workflow_id,
        request_id=payload.request_id,
        approval_type=payload.approval_type,
        proposed_plan=payload.proposed_plan,
        decision="PENDING",
    )

    db.add(approval_request)

    try:
        db.flush()
        supervisor_run = db.query(AgentRun.id).filter_by(
            workflow_id=payload.workflow_id, request_id=payload.request_id,
            agent_name="SUPERVISOR", execution_status="COMPLETED",
        ).first()
        if supervisor_run:
            start_approval_checkpoint(db, approval_request, current_user.id)
            record_audit_log(db, current_user.id, "WORKFLOW_PAUSED", "ApprovalRequest", approval_request.id)
            _, metadata = supervisor_review_metadata(db, approval_request)
            reviewer_id = metadata.get("reviewer_id")
            if reviewer_id is not None:
                create_notification(
                    db, user_id=reviewer_id, request_id=approval_request.request_id,
                    event_key=f"approval_requested:{approval_request.id}:user:{reviewer_id}",
                    notification_type="APPROVAL_REQUESTED", title="Approval review requested",
                    message=f"Approval #{approval_request.id} is awaiting your review.", send_email=True,
                )
        db.commit()
    except Exception:
        db.rollback()
        raise

    db.refresh(approval_request)

    return approval_request


@router.get("/{approval_id}/workflow")
def get_workflow_state(
    approval_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("ADMIN", "RELIEF_COORDINATOR")),
):
    approval = db.get(ApprovalRequest, approval_id)
    if approval is None:
        raise HTTPException(status_code=404, detail="Approval request not found")
    supervisor_run, metadata = supervisor_review_metadata(db, approval)
    if not supervisor_run:
        return {"workflow_id": approval.workflow_id, "status": "NOT_MANAGED"}
    return {
        "workflow_id": approval.workflow_id,
        "status": get_approval_checkpoint_state(db, approval, current_user.id),
        "reviewer_id": metadata.get("reviewer_id"),
        "expires_at": metadata.get("expires_at"),
    }


@router.post("/{approval_id}/expire")
def expire_approval(
    approval_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("ADMIN", "RELIEF_COORDINATOR")),
):
    approval = db.query(ApprovalRequest).filter(
        ApprovalRequest.id == approval_id
    ).with_for_update().first()
    if approval is None:
        raise HTTPException(status_code=404, detail="Approval request not found")
    if approval.decision != "PENDING":
        raise HTTPException(status_code=409, detail="Approval is already decided")
    run, metadata = supervisor_review_metadata(db, approval)
    deadline = review_deadline(metadata)
    now = datetime.now(timezone.utc)
    if run is None or deadline is None or now < deadline:
        raise HTTPException(status_code=409, detail="Approval has not expired")
    try:
        approval.decision = "EXPIRED"
        approval.decided_at = now
        approval.remarks = "Review deadline expired"
        db.flush()
        resume_approval_checkpoint(db, approval, current_user.id)
        record_audit_log(db, current_user.id, "APPROVAL_EXPIRED", "ApprovalRequest", approval.id)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {"workflow_id": approval.workflow_id, "status": "EXPIRED"}


@router.post("/{approval_id}/workflow/start")
def start_legacy_workflow(
    approval_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("ADMIN", "RELIEF_COORDINATOR")),
):
    """Recover a pending proposal only if its saved recommendation matches."""
    approval = db.query(ApprovalRequest).filter(
        ApprovalRequest.id == approval_id
    ).with_for_update().first()
    if approval is None:
        raise HTTPException(status_code=404, detail="Approval request not found")
    if approval.decision != "PENDING" or approval.approval_type != "ALLOCATION":
        raise HTTPException(status_code=409, detail="Only pending allocation proposals can be recovered")
    runs = db.query(AgentRun).filter_by(
        workflow_id=approval.workflow_id, request_id=approval.request_id,
        agent_name="SUPERVISOR", execution_status="COMPLETED",
    ).limit(2).all()
    if len(runs) != 1 or not isinstance(runs[0].output_data, dict):
        raise HTTPException(status_code=409, detail="A unique saved Supervisor recommendation is required")
    try:
        allocation = AllocationAgentResult.model_validate(runs[0].output_data.get("allocation"))
        saved_plan = allocation_recommendation_plan(allocation)
        if isinstance(runs[0].input_data, dict) and runs[0].input_data.get("vehicle_id") is not None:
            saved_plan["allocation_details"]["vehicle_id"] = runs[0].input_data["vehicle_id"]
        if allocation.request_id != approval.request_id or saved_plan != approval.proposed_plan:
            raise ValueError("Saved recommendation does not match proposal")
        start_approval_checkpoint(db, approval, current_user.id)
        record_audit_log(db, current_user.id, "WORKFLOW_RECOVERED", "ApprovalRequest", approval.id)
        db.commit()
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Proposal cannot be safely recovered") from exc
    except Exception:
        db.rollback()
        raise
    return {"workflow_id": approval.workflow_id, "status": "AWAITING_APPROVAL"}


# 2. Get all approval requests
@router.get(
    "/",
    response_model=list[ApprovalRequestResponse]
)
def get_all_approval_requests(
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    )
):
    return db.query(ApprovalRequest).order_by(
        ApprovalRequest.created_at.desc()
    ).all()


# 3. Get pending approval requests
# Keep this route before /{approval_id}.
@router.get(
    "/pending",
    response_model=list[ApprovalRequestResponse]
)
def get_pending_approval_requests(
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    )
):
    return db.query(ApprovalRequest).filter(
        ApprovalRequest.decision == "PENDING"
    ).order_by(
        ApprovalRequest.created_at.asc()
    ).all()


# 4. Get approval requests decided by the current user
@router.get(
    "/my-decisions",
    response_model=list[ApprovalRequestResponse]
)
def get_my_approval_decisions(
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    )
):
    return db.query(ApprovalRequest).filter(
        ApprovalRequest.approved_by == current_user.id,
        ApprovalRequest.decision.in_(["APPROVED", "REJECTED"])
    ).order_by(
        ApprovalRequest.decided_at.desc()
    ).all()


# 5. Get an approval request by ID
@router.get(
    "/{approval_id}",
    response_model=ApprovalRequestResponse
)
def get_approval_request(
    approval_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    )
):
    approval_request = db.query(ApprovalRequest).filter(
        ApprovalRequest.id == approval_id
    ).first()

    if not approval_request:
        raise HTTPException(
            status_code=404,
            detail="Approval request not found"
        )

    return approval_request


# 6. Approve or reject an approval request
@router.patch(
    "/{approval_id}/decision",
    response_model=ApprovalRequestResponse
)
def make_approval_decision(
    approval_id: int,
    payload: ApprovalDecisionUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    )
):
    approval_request = (
        db.query(ApprovalRequest)
        .filter(ApprovalRequest.id == approval_id)
        .with_for_update()
        .first()
    )

    if not approval_request:
        raise HTTPException(
            status_code=404,
            detail="Approval request not found"
        )

    if approval_request.decision != "PENDING":
        raise HTTPException(
            status_code=409,
            detail="This approval request has already been decided"
        )

    supervisor_run, metadata = supervisor_review_metadata(db, approval_request)
    reviewer_id = metadata.get("reviewer_id")
    if reviewer_id is not None and (type(reviewer_id) is not int or reviewer_id <= 0):
        raise HTTPException(status_code=409, detail="Invalid assigned reviewer")
    if reviewer_id is not None and reviewer_id != current_user.id:
        raise HTTPException(status_code=403, detail="This proposal is assigned to another reviewer")
    deadline = review_deadline(metadata)
    if deadline is not None and datetime.now(timezone.utc) >= deadline:
        raise HTTPException(status_code=409, detail="Approval deadline expired; expire the workflow before creating a new proposal")

    relief_request = db.query(ReliefRequest).filter(
        ReliefRequest.id == approval_request.request_id
    ).first()

    if not relief_request:
        raise HTTPException(
            status_code=404,
            detail="Related relief request not found"
        )

    approval_request.decision = payload.decision
    approval_request.approved_by = current_user.id
    approval_request.remarks = payload.remarks
    approval_request.decided_at = datetime.now(timezone.utc)

    # An approved plan allows the relief request to proceed
    # to the allocation stage.
    # Only an approved allocation workflow may advance
    # the relief request to APPROVED.
    if (
        payload.decision == "APPROVED"
        and approval_request.approval_type == "ALLOCATION"
    ):
        if relief_request.status not in ("PENDING", "UNDER_REVIEW"):
            raise HTTPException(
                status_code=409,
                detail="Relief request cannot be approved in its current status",
            )

        relief_request.status = "APPROVED"

    record_audit_log(
     db=db,
        user_id=current_user.id,
        action="APPROVAL_DECIDED",
        entity_type="ApprovalRequest",
        entity_id=approval_request.id,
        description=(
            f"Decision {payload.decision} recorded for "
            f"approval request {approval_request.id}, "
            f"related to relief request {approval_request.request_id}"
        ),
    )

    try:
        if supervisor_run:
            db.flush()
            workflow_status = resume_approval_checkpoint(db, approval_request, current_user.id)
            record_audit_log(db, current_user.id, "WORKFLOW_RESUMED", "ApprovalRequest", approval_request.id, workflow_status)
            initiator_id = metadata.get("initiated_by_user_id")
            initiator = db.get(User, initiator_id) if type(initiator_id) is int else None
            if initiator is not None and initiator.is_active:
                create_notification(
                    db, user_id=initiator.id, request_id=approval_request.request_id,
                    event_key=f"approval_decided:{approval_request.id}:user:{initiator.id}",
                    notification_type="APPROVAL_DECIDED", title="Approval decision recorded",
                    message=f"Approval #{approval_request.id} was {payload.decision.lower()}.", send_email=True,
                )
        db.commit()
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Workflow could not be resumed; review was not saved") from exc
    except Exception:
        db.rollback()
        raise

    db.refresh(approval_request)

    return approval_request
