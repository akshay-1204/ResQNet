from datetime import datetime, timezone
import os

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.core.dependencies import get_current_user, require_roles
from app.database.db import get_db
from app.models.models import Notification, ReliefRequest, User
from app.schemas.notification import NotificationResponse
from app.utils.email import send_disaster_alert_email
from app.api.routes.audit_logs import record_audit_log


router = APIRouter(prefix="/notifications", tags=["Notifications"])


@router.post("/{notification_id}/email/dispatch", response_model=NotificationResponse)
def dispatch_notification_email(
    notification_id: int,
    retry_failed: bool = False,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("ADMIN")),
):
    """Submit a committed queued notification to SMTP, tracking the result.

    SMTP acknowledgement is not inbox delivery. A crash after SMTP accepts a
    message but before the database commit can cause a later duplicate.
    """
    notification = db.query(Notification).filter(
        Notification.id == notification_id
    ).with_for_update().first()
    if notification is None:
        raise HTTPException(status_code=404, detail="Notification not found")
    if notification.email_status == "SENT":
        return notification
    if notification.email_status == "FAILED" and not retry_failed:
        raise HTTPException(status_code=409, detail="Use retry_failed to retry a failed delivery")
    if notification.email_status not in {"PENDING", "FAILED"}:
        raise HTTPException(status_code=409, detail="Notification is not queued for email")
    recipient = db.get(User, notification.user_id)
    request = db.get(ReliefRequest, notification.request_id) if notification.request_id else None
    if recipient is None or not recipient.is_active or request is None:
        raise HTTPException(status_code=409, detail="Notification recipient or relief request is unavailable")

    sent = send_disaster_alert_email(
        recipient_email=recipient.email, full_name=recipient.full_name,
        notification_title=notification.title, notification_message=notification.message,
        request_id=request.id, request_status=request.status,
    )
    captured = sent and os.getenv("RESQNET_EMAIL_TRANSPORT", "SMTP").strip().upper() == "CAPTURE"
    notification.email_status = "CAPTURED" if captured else "SENT" if sent else "FAILED"
    notification.sent_at = datetime.now(timezone.utc) if sent and not captured else None
    try:
        record_audit_log(
            db, current_user.id,
            "EMAIL_CAPTURED" if captured else "EMAIL_SUBMITTED" if sent else "EMAIL_FAILED",
            "Notification", notification.id,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(notification)
    return notification


@router.get("/me", response_model=list[NotificationResponse])
def get_my_notifications(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Return only the current user's notifications, newest first."""
    return (
        db.query(Notification)
        .filter(Notification.user_id == current_user.id)
        .order_by(Notification.created_at.desc(), Notification.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )


@router.patch("/{notification_id}/read", response_model=NotificationResponse)
def mark_notification_as_read(
    notification_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Mark a notification as read; users cannot alter another user's inbox."""
    notification = db.get(Notification, notification_id)

    if notification is None:
        raise HTTPException(status_code=404, detail="Notification not found")

    if notification.user_id != current_user.id:
        raise HTTPException(
            status_code=403,
            detail="You can mark only your own notifications as read",
        )

    if not notification.is_read:
        notification.is_read = True
        db.commit()
        db.refresh(notification)

    return notification


@router.get("/", response_model=list[NotificationResponse])
def get_all_notifications(
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("ADMIN", "RELIEF_COORDINATOR")),
):
    """Allow operations staff to review notification delivery state."""
    return (
        db.query(Notification)
        .order_by(Notification.created_at.desc(), Notification.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
