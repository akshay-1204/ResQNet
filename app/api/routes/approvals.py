
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.database.db import get_db
from app.models.models import ApprovalRequest, ReliefRequest, User
from app.schemas.approval import (
    ApprovalRequestCreate,
    ApprovalDecisionUpdate,
    ApprovalRequestResponse
)
from app.core.dependencies import require_roles
from app.api.routes.audit_logs import record_audit_log

router = APIRouter(
    prefix="/approvals",
    tags=["Approval Requests"]
)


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
        db.commit()
    except Exception:
        db.rollback()
        raise

    db.refresh(approval_request)

    return approval_request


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
        db.commit()
    except Exception:
        db.rollback()
        raise

    db.refresh(approval_request)

    return approval_request
