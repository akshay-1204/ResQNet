"""Keep the local QA read-only inspector aligned with SQLAlchemy models."""

from app.models.models import Notification


def test_notification_aggregate_uses_real_status_column():
    assert hasattr(Notification, "email_status")
    assert not hasattr(Notification, "status")
