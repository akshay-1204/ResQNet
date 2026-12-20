
from typing import Literal, TypedDict


ApprovalDecision = Literal[
    "PENDING",
    "APPROVED",
    "REJECTED",
    "EXPIRED",
    "CHANGES_REQUESTED",
]


class SupervisorCheckpointState(TypedDict, total=False):
    """
    Serializable state for persistent Supervisor workflows.

    Store identifiers and simple values only.

    Never persist:
    - SQLAlchemy sessions or ORM objects
    - Database credentials or API keys
    - Authentication tokens
    - Trusted authorization decisions
    """


    workflow_id: str
    proposal_sha256: str
    request_id: int
    initiated_by_user_id: int

    requested_quantities: dict[int, int]

    policy_document_id: int | None
    policy_question: str | None

    approval_request_id: int | None
    allocation_id: int | None
    approval_decision: ApprovalDecision

    workflow_status: Literal[
        "ANALYZING",
        "AWAITING_APPROVAL",
        "APPROVED",
        "REJECTED",
        "EXPIRED",
        "CHANGES_REQUESTED",
        "COMPLETED",
        "FAILED",
    ]
