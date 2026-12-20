
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from app.models.models import (
    Notification,
    User,
    ReliefRequest,
)


EMAIL_STATUSES = {
    "NOT_REQUIRED",
    "PENDING",
    "CAPTURED",
    "SENT",
    "FAILED",
}


def create_notification(
    db: Session,
    *,
    user_id: int,
    event_key: str,
    notification_type: str,
    title: str,
    message: str,
    request_id: int | None = None,
    send_email: bool = False,
) -> Notification:
    """
    Create an in-app notification record.

    This function does not send emails.
    Call only after the relevant application event
    has been authorized and validated.

    The caller owns the database transaction.
    """

    if not event_key or not event_key.strip():
        raise ValueError("event_key is required")

    if not title or not title.strip():
        raise ValueError("title is required")

    if not message or not message.strip():
        raise ValueError("message is required")

    recipient = db.get(User, user_id)

    if recipient is None or not recipient.is_active:
        raise ValueError("Recipient must be an active user")

    if request_id is not None:
        relief_request = db.get(ReliefRequest, request_id)

        if relief_request is None:
            raise ValueError("Relief request does not exist")

    existing_notification = (
        db.query(Notification)
        .filter(Notification.event_key == event_key)
        .first()
    )

    if existing_notification is not None:
        if existing_notification.user_id != user_id:
            raise ValueError(
                "Notification event key belongs "
                "to a different recipient"
            )

        if existing_notification.request_id != request_id:
            raise ValueError(
                "Notification event key belongs "
                "to a different relief request"
            )

        return existing_notification

    notification = Notification(
        user_id=user_id,
        request_id=request_id,
        event_key=event_key.strip(),
        notification_type=notification_type,
        title=title.strip(),
        message=message.strip(),
        email_status=(
            "PENDING" if send_email else "NOT_REQUIRED"
        ),
        is_read=False,
    )

    db.add(notification)
    db.flush()

    return notification


def validate_citizen_notification_recipient(
    db: Session,
    *,
    user_id: int,
    request_id: int,
) -> None:
    """
    Verify that a relief request belongs to the
    citizen receiving the notification.

    Raises ValueError if ownership cannot be verified.

    This helper is for citizen request notifications,
    not coordinator or administrative notifications.
    """

    from app.models.models import Citizen

    recipient = db.get(User, user_id)

    if recipient is None or not recipient.is_active:
        raise ValueError("Recipient must be an active user")

    if recipient.role != "CITIZEN":
        raise ValueError(
            "Recipient is not a citizen"
        )

    relief_request = db.get(ReliefRequest, request_id)

    if relief_request is None:
        raise ValueError("Relief request does not exist")

    citizen_profile = db.get(
        Citizen,
        relief_request.citizen_id,
    )

    if (
        citizen_profile is None
        or citizen_profile.user_id != user_id
    ):
        raise ValueError(
            "Recipient does not own this relief request"
        )


def record_request_received_notification(
    db: Session,
    *,
    user_id: int,
    request_id: int,
) -> Notification:
    """
    Record a citizen's request-received notification.

    Must be called only by a trusted backend workflow
    handling an actual relief-request creation event.

    Verifies citizen ownership before creating the record.

    Does not send email, commit, or approve allocations.
    """

    validate_citizen_notification_recipient(
        db,
        user_id=user_id,
        request_id=request_id,
    )

    request = db.get(ReliefRequest, request_id)

    if request is None:
        raise ValueError("Relief request does not exist")

    # Stable event key for the same citizen and request.
    event_key = (
        f"request_received:{request_id}:user:{user_id}"
    )

    notification = create_notification(
        db,
        user_id=user_id,
        request_id=request_id,
        event_key=event_key,
        notification_type="REQUEST_RECEIVED",
        title="Relief Request Received",
        message=(
            f"Your relief request #{request_id} "
            "has been recorded in ResQNet. "
            "Please check your dashboard for "
            "verified status updates."
        ),
        send_email=False,
    )

    return notification
