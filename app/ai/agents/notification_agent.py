
from typing import TypedDict

from langgraph.graph import StateGraph, START, END
from sqlalchemy.orm import Session

from app.models.models import (
    ApprovalRequest, Allocation, ReliefRequest, User, Citizen, Assignment,
    Volunteer, OrganizationApplicant, AssignmentProgress, DeliveryConfirmation,
    AllocationItem, AgentRun, AdminMFACredential,
)

from app.schemas.notification_agent import (
    NotificationDraft,
    NotificationAgentResult,
    NotificationType,
)
from app.core.safe_tracing import traced

from app.services.notification_service import (
    validate_citizen_notification_recipient,
)


def _assigned_operation_for_user(db: Session, request_id: int, user_id: int) -> int | None:
    """Return a request assignment only when the user owns its responder profile."""
    assignments = db.query(Assignment).join(
        Allocation, Assignment.allocation_id == Allocation.id,
    ).filter(Allocation.request_id == request_id).order_by(Assignment.id.desc()).all()
    for assignment in assignments:
        if assignment.volunteer_id is not None and db.query(Volunteer.id).filter_by(
            id=assignment.volunteer_id, user_id=user_id,
        ).first():
            return assignment.id
        if assignment.organization_id is not None and db.query(OrganizationApplicant.user_id).filter_by(
            organization_id=assignment.organization_id, user_id=user_id,
        ).first():
            return assignment.id
    return None


class NotificationAgentState(TypedDict, total=False):
    request_id: int
    user_id: int
    notification_type: NotificationType

    request_status: str
    assignment_id: int
    recipient_email: str

    result: NotificationAgentResult


def build_notification_graph(db: Session):
    """
    Build a read-only LangGraph Notification Agent.

    This graph prepares notification drafts only.

    It does not:
    - Send SMTP emails
    - Save notification records
    - Approve relief allocations
    - Commit database transactions
    """

    def load_request(state: NotificationAgentState) -> dict:
        request_id = state["request_id"]

        if request_id <= 0:
            raise ValueError("request_id must be positive")

        request = db.get(ReliefRequest, request_id)

        if request is None:
            raise ValueError("Relief request does not exist")

        if not request.status or not request.status.strip():
            raise ValueError("Relief request status is missing")

        return {
            "request_status": request.status.strip().upper(),
        }

    def validate_recipient(
        state: NotificationAgentState,
    ) -> dict:
        user_id = state["user_id"]
        request_id = state["request_id"]

        if user_id <= 0:
            raise ValueError("user_id must be positive")

        recipient = db.get(User, user_id)
        if recipient is None or not recipient.email:
            raise ValueError("Recipient email is unavailable")

        kind = state["notification_type"]
        assignment_id = None
        if kind in {"REQUEST_RECEIVED", "REQUEST_STATUS_UPDATED", "ALLOCATION_APPROVED", "OPERATIONAL_CANCELLATION"}:
            try:
                validate_citizen_notification_recipient(db, user_id=user_id, request_id=request_id)
            except ValueError:
                # Cancellation may belong to an authorized responder as well.
                if kind != "OPERATIONAL_CANCELLATION":
                    raise
                assignment_id = _assigned_operation_for_user(db, request_id, user_id)
                if assignment_id is None:
                    raise ValueError("Recipient has no authorized operation relationship") from None
        elif kind == "PROPOSAL_AWAITING_APPROVAL":
            approval = db.query(ApprovalRequest).filter_by(request_id=request_id, decision="PENDING").order_by(ApprovalRequest.id.desc()).first()
            run = db.query(AgentRun).filter_by(workflow_id=approval.workflow_id, request_id=request_id,
                agent_name="SUPERVISOR", execution_status="COMPLETED").first() if approval else None
            metadata = run.input_data if run and isinstance(run.input_data, dict) else {}
            reviewer = db.get(User, user_id)
            mfa = db.get(AdminMFACredential, user_id)
            if (reviewer is None or not reviewer.is_active or metadata.get("reviewer_id") != user_id
                    or reviewer.role != "ADMIN" or mfa is None or mfa.confirmed_at is None):
                raise ValueError("Recipient is not an eligible assigned administrator reviewer")
        elif kind == "PROPOSAL_REVISION_REQUESTED":
            approval = db.query(ApprovalRequest).filter_by(request_id=request_id, decision="CHANGES_REQUESTED").order_by(ApprovalRequest.id.desc()).first()
            run = db.query(AgentRun).filter_by(workflow_id=approval.workflow_id, request_id=request_id,
                agent_name="SUPERVISOR", execution_status="COMPLETED").first() if approval else None
            metadata = run.input_data if run and isinstance(run.input_data, dict) else {}
            if metadata.get("initiated_by_user_id") != user_id:
                raise ValueError("Recipient did not initiate the revised proposal")
        else:
            assignment_id = _assigned_operation_for_user(db, request_id, user_id)
            if assignment_id is None:
                raise ValueError("Recipient has no authorized assignment for this request")

        return {
            "recipient_email": recipient.email,
            "assignment_id": assignment_id,
        }

    def prepare_notification(
        state: NotificationAgentState,
    ) -> dict:
        notification_type = state["notification_type"]
        request_id = state["request_id"]
        request_status = state["request_status"]

        if notification_type == "REQUEST_RECEIVED":
            # Batch 6's legacy database default is PENDING; both values are
            # valid pre-analysis intake states. The event key prevents replay.
            verified_event = request_status in {"SUBMITTED", "PENDING"}
        elif notification_type == "ALLOCATION_APPROVED":
            allocation = db.query(Allocation).join(
                ApprovalRequest, Allocation.approval_request_id == ApprovalRequest.id,
            ).filter(
                Allocation.request_id == request_id,
                ApprovalRequest.decision == "APPROVED",
                ApprovalRequest.approved_by.is_not(None),
            ).order_by(Allocation.id.desc()).first()
            verified_event = allocation is not None
        elif notification_type == "REQUEST_STATUS_UPDATED":
            from app.models.models import ReliefRequestStatusHistory
            verified_event = db.query(ReliefRequestStatusHistory.id).filter_by(request_id=request_id).first() is not None
        elif notification_type in {"PROPOSAL_AWAITING_APPROVAL", "PROPOSAL_REVISION_REQUESTED"}:
            expected = "PENDING" if notification_type == "PROPOSAL_AWAITING_APPROVAL" else "CHANGES_REQUESTED"
            verified_event = db.query(ApprovalRequest.id).filter_by(request_id=request_id, decision=expected).first() is not None
        elif notification_type == "OPERATIONAL_CANCELLATION" and not state.get("assignment_id"):
            verified_event = request_status == "CANCELLED" or db.query(Allocation.id).filter_by(
                request_id=request_id, status="CANCELLED",
            ).first() is not None
        elif notification_type in {"ASSIGNMENT_AVAILABLE", "ASSIGNMENT_ACCEPTED", "DELIVERY_PROGRESS",
                                    "PARTIAL_FULFILLMENT", "DELIVERY_COMPLETED", "OPERATIONAL_CANCELLATION"}:
            assignment = db.get(Assignment, state.get("assignment_id")) if state.get("assignment_id") else None
            allocation = db.get(Allocation, assignment.allocation_id) if assignment else None
            if assignment is None or allocation is None or allocation.request_id != request_id:
                verified_event = False
            elif notification_type == "ASSIGNMENT_AVAILABLE":
                verified_event = assignment.status == "ASSIGNED"
            elif notification_type == "ASSIGNMENT_ACCEPTED":
                verified_event = assignment.status == "ACCEPTED"
            elif notification_type == "DELIVERY_PROGRESS":
                verified_event = db.query(AssignmentProgress.id).filter_by(assignment_id=assignment.id).first() is not None
            elif notification_type == "PARTIAL_FULFILLMENT":
                verified_event = assignment.status == "PARTIALLY_COMPLETED" or db.query(AllocationItem.id).filter(
                    AllocationItem.allocation_id == assignment.allocation_id,
                    AllocationItem.delivered_quantity > 0,
                    AllocationItem.delivered_quantity < AllocationItem.quantity,
                ).first() is not None
            elif notification_type == "DELIVERY_COMPLETED":
                verified_event = assignment.status == "COMPLETED" and db.query(DeliveryConfirmation.id).join(
                    AllocationItem, DeliveryConfirmation.allocation_item_id == AllocationItem.id,
                ).filter(AllocationItem.allocation_id == assignment.allocation_id).first() is not None
            else:
                verified_event = assignment.status == "CANCELLED" or allocation.status == "CANCELLED"
        else:
            verified_event = False
        if not verified_event:
            raise ValueError(
                "Notification event is not backed by a committed operational record"
            )

        request = db.get(ReliefRequest, request_id)
        public_ref = request.public_reference_id if request else ""
        if notification_type == "ALLOCATION_APPROVED":
            title = "Relief plan approved"
            message = (
                f"A relief plan for request {public_ref} has been approved and recorded. "
                "Check your ResQNet account for the latest status. Approval does not mean that delivery has been completed."
            )
        elif notification_type == "REQUEST_RECEIVED":
            title = "ResQNet Relief Request Update"
            message = (
                f"Your relief request {public_ref} is recorded in ResQNet. "
                f"Its current status is {request_status}. Please check your dashboard for updates."
            )
        else:
            title = {
                "REQUEST_STATUS_UPDATED": "Relief request status updated",
                "PROPOSAL_AWAITING_APPROVAL": "Allocation proposal awaiting review",
                "PROPOSAL_REVISION_REQUESTED": "Allocation proposal revision requested",
                "ASSIGNMENT_AVAILABLE": "A disaster response assignment is available",
                "ASSIGNMENT_ACCEPTED": "Assignment accepted",
                "DELIVERY_PROGRESS": "Delivery progress recorded",
                "PARTIAL_FULFILLMENT": "Partial assistance recorded",
                "DELIVERY_COMPLETED": "Delivery completion recorded",
                "OPERATIONAL_CANCELLATION": "Operational assignment cancelled",
            }[notification_type]
            message = f"A ResQNet operational update was recorded for request {public_ref}. Sign in to view the information available to your role."

        draft = NotificationDraft(
            user_id=state["user_id"],
            request_id=request_id,
            notification_type=notification_type,
            title=title,
            message=message,
            recipient_email=state["recipient_email"],
            request_status=request_status,
        )

        result = NotificationAgentResult(
            request_id=request_id,
            user_id=state["user_id"],
            notification_type=notification_type,
            notification_draft=draft,
            authorized_recipient=True,
            requires_event_verification=False,
            email_sent=False,
            notification_saved=False,
            missing_information=[],
        )

        return {"result": result}

    graph = StateGraph(NotificationAgentState)

    graph.add_node("load_request", load_request)
    graph.add_node("validate_recipient", validate_recipient)
    graph.add_node("prepare_notification", prepare_notification)

    graph.add_edge(START, "load_request")
    graph.add_edge("load_request", "validate_recipient")
    graph.add_edge("validate_recipient", "prepare_notification")
    graph.add_edge("prepare_notification", END)

    return graph.compile()


@traced("agent.notification")
def analyze_notification_request(
    db: Session,
    *,
    request_id: int,
    user_id: int,
    notification_type: NotificationType = "REQUEST_RECEIVED",
    assignment_id: int | None = None,
) -> NotificationAgentResult:
    """
    Prepare a notification draft for an authorized
    citizen's relief request.

    Does not persist or dispatch notifications.

    Caller must separately verify that a genuine
    application event occurred before dispatch.
    """

    if request_id <= 0:
        raise ValueError("request_id must be positive")

    if user_id <= 0:
        raise ValueError("user_id must be positive")

    if notification_type not in {
        "REQUEST_RECEIVED", "REQUEST_STATUS_UPDATED", "ALLOCATION_APPROVED",
        "PROPOSAL_AWAITING_APPROVAL", "PROPOSAL_REVISION_REQUESTED",
        "ASSIGNMENT_AVAILABLE", "ASSIGNMENT_ACCEPTED", "DELIVERY_PROGRESS",
        "PARTIAL_FULFILLMENT", "DELIVERY_COMPLETED", "OPERATIONAL_CANCELLATION",
    }:
        raise ValueError(
            "Unsupported or unverified notification event"
        )

    graph = build_notification_graph(db)

    final_state = graph.invoke({
        "request_id": request_id,
        "user_id": user_id,
        "notification_type": notification_type,
        **({"assignment_id": assignment_id} if assignment_id is not None else {}),
    })

    return NotificationAgentResult.model_validate(
        final_state["result"]
    )
