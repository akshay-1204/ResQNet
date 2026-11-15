
from typing import TypedDict

from langgraph.graph import StateGraph, START, END
from sqlalchemy.orm import Session

from app.models.models import ReliefRequest, User

from app.schemas.notification_agent import (
    NotificationDraft,
    NotificationAgentResult,
    NotificationType,
)

from app.services.notification_service import (
    validate_citizen_notification_recipient,
)


class NotificationAgentState(TypedDict, total=False):
    request_id: int
    user_id: int
    notification_type: NotificationType

    request_status: str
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

        # Reuse the existing tested authorization helper.
        validate_citizen_notification_recipient(
            db,
            user_id=user_id,
            request_id=request_id,
        )

        recipient = db.get(User, user_id)

        if recipient is None or not recipient.email:
            raise ValueError("Recipient email is unavailable")

        return {
            "recipient_email": recipient.email,
        }

    def prepare_notification(
        state: NotificationAgentState,
    ) -> dict:
        notification_type = state["notification_type"]

        # Other event types require authenticated event
        # records and additional approval verification.
        if notification_type != "REQUEST_RECEIVED":
            raise ValueError(
                "This notification type is not enabled "
                "until event verification is implemented"
            )

        request_id = state["request_id"]
        request_status = state["request_status"]

        title = "ResQNet Relief Request Update"

        message = (
            f"Your relief request #{request_id} "
            "is recorded in ResQNet. "
            f"Its current status is {request_status}. "
            "Please check your dashboard for updates."
        )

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
            requires_event_verification=True,
            email_sent=False,
            notification_saved=False,
            missing_information=[
                "verified_application_event"
            ],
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


def analyze_notification_request(
    db: Session,
    *,
    request_id: int,
    user_id: int,
    notification_type: NotificationType = "REQUEST_RECEIVED",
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

    if notification_type != "REQUEST_RECEIVED":
        raise ValueError(
            "Unsupported or unverified notification event"
        )

    graph = build_notification_graph(db)

    final_state = graph.invoke({
        "request_id": request_id,
        "user_id": user_id,
        "notification_type": notification_type,
    })

    return NotificationAgentResult.model_validate(
        final_state["result"]
    )
