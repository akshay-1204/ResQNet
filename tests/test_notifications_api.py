from datetime import datetime, timezone
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.dependencies import get_current_user
from app.database.database import engine
from app.database.db import get_db
from app.main import app
from app.models.models import Notification, User


def test_notification_inbox_is_owner_scoped_and_can_be_marked_read():
    """Exercise the API against a rollback-only test transaction."""
    test_engine = create_engine(engine.url.set(database="resqnet_test_db"))

    with test_engine.connect() as connection:
        transaction = connection.begin()
        assert connection.exec_driver_sql("SELECT current_database()").scalar() == "resqnet_test_db"
        session = Session(
            bind=connection,
            join_transaction_mode="create_savepoint",
        )

        suffix = uuid4().hex[:10]
        owner = User(
            full_name="Notification API Owner",
            email=f"notification-owner-{suffix}@example.com",
            phone=f"7{suffix[:9]}",
            hashed_password="test-only",
            role="CITIZEN",
            is_active=True,
        )
        other_user = User(
            full_name="Notification API Other User",
            email=f"notification-other-{suffix}@example.com",
            phone=f"8{suffix[:9]}",
            hashed_password="test-only",
            role="CITIZEN",
            is_active=True,
        )
        session.add_all([owner, other_user])
        session.flush()

        owner_notification = Notification(
            user_id=owner.id,
            event_key=f"owner-notification:{suffix}",
            notification_type="REQUEST_RECEIVED",
            title="Request received",
            message="Your request has been received.",
            created_at=datetime.now(timezone.utc),
        )
        other_notification = Notification(
            user_id=other_user.id,
            event_key=f"other-notification:{suffix}",
            notification_type="REQUEST_RECEIVED",
            title="Other request",
            message="This belongs to a different user.",
            created_at=datetime.now(timezone.utc),
        )
        session.add_all([owner_notification, other_notification])
        session.flush()

        def override_db():
            yield session

        def override_user():
            return owner

        app.dependency_overrides[get_db] = override_db
        app.dependency_overrides[get_current_user] = override_user

        try:
            with TestClient(app) as client:
                inbox = client.get("/notifications/me")
                assert inbox.status_code == 200
                assert [item["id"] for item in inbox.json()] == [
                    owner_notification.id
                ]

                forbidden = client.patch(
                    f"/notifications/{other_notification.id}/read"
                )
                assert forbidden.status_code == 403

                marked_read = client.patch(
                    f"/notifications/{owner_notification.id}/read"
                )
                assert marked_read.status_code == 200
                assert marked_read.json()["is_read"] is True
        finally:
            app.dependency_overrides.clear()
            session.close()
            transaction.rollback()
            test_engine.dispose()
