
from pydantic import BaseModel, Field, ConfigDict
from typing import Literal


NotificationType = Literal[
    "REQUEST_RECEIVED",
    "REQUEST_STATUS_UPDATED",
    "ALLOCATION_APPROVED",
    "PROPOSAL_AWAITING_APPROVAL",
    "PROPOSAL_REVISION_REQUESTED",
    "ASSIGNMENT_AVAILABLE",
    "ASSIGNMENT_ACCEPTED",
    "DELIVERY_PROGRESS",
    "PARTIAL_FULFILLMENT",
    "DELIVERY_COMPLETED",
    "OPERATIONAL_CANCELLATION",
]


class NotificationDraft(BaseModel):
    """
    Prepared notification content.

    A draft is not an authorization to send email
    or create a permanent notification.
    """

    user_id: int = Field(gt=0)
    request_id: int = Field(gt=0)

    notification_type: NotificationType

    title: str = Field(min_length=1, max_length=200)
    message: str = Field(min_length=1)

    recipient_email: str = Field(min_length=3)

    request_status: str = Field(min_length=1)

    model_config = ConfigDict(extra="forbid")


class NotificationAgentResult(BaseModel):
    """
    Result produced by the LangGraph Notification Agent.
    """

    request_id: int = Field(gt=0)
    user_id: int = Field(gt=0)

    notification_type: NotificationType

    notification_draft: NotificationDraft | None = None

    authorized_recipient: bool = False

    requires_event_verification: bool = True

    email_sent: bool = False

    notification_saved: bool = False

    missing_information: list[str] = Field(
        default_factory=list
    )

    model_config = ConfigDict(extra="forbid")
