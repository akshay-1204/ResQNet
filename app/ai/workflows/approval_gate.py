
from typing import Literal

from sqlalchemy.orm import Session

from app.models.models import (
    ApprovalRequest,
    AdminMFACredential,
    ReliefRequest,
    User,
)
from app.schemas.supervisor_checkpoint import (
    SupervisorCheckpointState,
)

ApprovalStatus = Literal[
    "PENDING",
    "APPROVED",
    "REJECTED",
    "EXPIRED",
    "CHANGES_REQUESTED",
]

ALLOWED_ROLES = {
    "ADMIN",
    "RELIEF_COORDINATOR",
}


def verify_workflow_approval(
    db: Session,
    workflow_id: str,
    request_id: int,
    acting_user_id: int,
) -> ApprovalStatus:
    """
    Read and verify a recorded human allocation decision.

    This function is read-only.

    It does not:
    - Approve a request
    - Resume a LangGraph workflow
    - Create an allocation
    - Reserve shelter capacity or inventory

    Its result must not independently authorize
    an allocation. The existing allocation service
    remains responsible for final validation.
    """

    if not isinstance(workflow_id, str):
        raise ValueError("Invalid workflow ID")

    if not workflow_id.strip() or len(workflow_id) > 100:
        raise ValueError("Invalid workflow ID")

    if type(request_id) is not int or request_id <= 0:
        raise ValueError("Invalid relief request ID")

    if type(acting_user_id) is not int or acting_user_id <= 0:
        raise PermissionError("Invalid acting user ID")

    # Always load the current user's role from PostgreSQL.
    acting_user = db.get(User, acting_user_id)

    if (
        acting_user is None
        or not acting_user.is_active
        or acting_user.role not in ALLOWED_ROLES
    ):
        raise PermissionError(
            "User is not authorized to resume this workflow"
        )

    relief_request = db.get(ReliefRequest, request_id)

    if relief_request is None:
        raise ValueError("Relief request not found")

    approvals = (
        db.query(ApprovalRequest)
        .filter(
            ApprovalRequest.workflow_id == workflow_id,
            ApprovalRequest.request_id == request_id,
            ApprovalRequest.approval_type == "ALLOCATION",
        )
        .limit(2)
        .all()
    )

    if not approvals:
        raise ValueError(
            "No matching allocation approval found"
        )

    if len(approvals) != 1:
        raise ValueError(
            "Ambiguous approval records for this workflow"
        )

    approval = approvals[0]

    if approval.decision == "PENDING":
        if (
            approval.approved_by is not None
            or approval.decided_at is not None
        ):
            raise ValueError(
                "Pending approval has inconsistent metadata"
            )

        return "PENDING"

    if approval.decision == "EXPIRED":
        if approval.approved_by is not None or approval.decided_at is None:
            raise ValueError("Expired approval has inconsistent metadata")
        return "EXPIRED"

    if approval.decision not in ("APPROVED", "REJECTED", "CHANGES_REQUESTED"):
        raise ValueError("Unsupported approval decision")

    if (
        approval.approved_by is None
        or approval.decided_at is None
    ):
        raise ValueError(
            "Approval decision lacks human review metadata"
        )

    approver = db.get(User, approval.approved_by)

    if (
        approver is None
        or approver.role != "ADMIN"
    ):
        raise PermissionError(
            "Critical allocation approval must be recorded by an administrator"
        )

    mfa = db.query(AdminMFACredential).filter(
        AdminMFACredential.user_id == approver.id,
        AdminMFACredential.confirmed_at.is_not(None),
    ).first()
    if mfa is None:
        raise PermissionError("Administrator approval requires confirmed MFA")

    if approval.decision not in {"APPROVED", "REJECTED", "CHANGES_REQUESTED"}:
        raise ValueError("Unsupported approval decision")

    return approval.decision


def verify_checkpoint_approval(
    db: Session,
    state: SupervisorCheckpointState,
    acting_user_id: int,
) -> ApprovalStatus:
    """
    Match checkpoint identity to a database approval record.

    Read-only verification. Does not resume the graph
    or authorize allocation execution.
    """

    workflow_id = state.get("workflow_id")
    request_id = state.get("request_id")
    approval_id = state.get("approval_request_id")

    if (
        not isinstance(workflow_id, str)
        or not workflow_id.strip()
        or len(workflow_id) > 100
    ):
        raise ValueError("Invalid checkpoint workflow ID")

    if type(request_id) is not int or request_id <= 0:
        raise ValueError("Invalid checkpoint request ID")

    if type(approval_id) is not int or approval_id <= 0:
        raise ValueError("Invalid checkpoint approval ID")

    if type(acting_user_id) is not int or acting_user_id <= 0:
        raise PermissionError("Invalid acting user ID")

    # Confirm the exact approval record referenced by the state.
    approval = db.get(ApprovalRequest, approval_id)

    if approval is None:
        raise ValueError("Checkpoint approval record not found")

    if (
        approval.workflow_id != workflow_id
        or approval.request_id != request_id
        or approval.approval_type != "ALLOCATION"
    ):
        raise ValueError(
            "Checkpoint identity does not match approval record"
        )

    # Delegate decision and user-role validation
    # to the existing database approval gate.
    return verify_workflow_approval(
        db=db,
        workflow_id=workflow_id,
        request_id=request_id,
        acting_user_id=acting_user_id,
    )
