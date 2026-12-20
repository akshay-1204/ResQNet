from datetime import datetime, timezone
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.main import app
from app.database.database import engine
from app.database.db import get_db
from app.core.dependencies import get_current_user
from app.models.models import (
    AffectedArea,
    User,
    Citizen,
    DisasterEvent,
    ReliefRequest,
    Notification,
)


@pytest.fixture
def test_context():
    # Always use the dedicated test database.
    test_url = engine.url.set(database="resqnet_test_db")

    test_engine = create_engine(test_url)

    db = None

    try:
        with test_engine.connect() as connection:
            transaction = connection.begin()

            try:
                actual_database = connection.exec_driver_sql(
                    "SELECT current_database()"
                ).scalar()

                assert actual_database == "resqnet_test_db"

                db = Session(
                    bind=connection,
                    join_transaction_mode="create_savepoint",
                )

                user = User(
                    full_name="Notification API Test Citizen",
                    email="notification-api-test@example.com",
                    phone="9111111111",
                    hashed_password="test-only-not-for-login",
                    role="CITIZEN",
                    is_active=True,
                )
                db.add(user)
                db.flush()

                citizen = Citizen(
                    user_id=user.id,
                    location="Test Location",
                )
                db.add(citizen)

                disaster = DisasterEvent(
                    event_name="Notification API Integration Test",
                    disaster_type="FLOOD",
                    affected_location="Test Location",
                    severity="HIGH",
                    status="ACTIVE",
                    started_at=datetime.now(timezone.utc),
                    latitude=17.385,
                    longitude=78.4867,
                    red_radius_km=5,
                    yellow_radius_km=10,
                    green_radius_km=20,
                    supported_relief_categories=["FOOD"],
                )
                db.add(disaster)
                db.flush()
                db.add(AffectedArea(
                    disaster_id=disaster.id,
                    name="Synthetic notification test area",
                    severity="HIGH",
                    state="Test State",
                    district="Test District",
                    city="Test City",
                    created_by_id=user.id,
                ))
                db.flush()
                from app.services.disaster_operations import configuration_snapshot
                configuration_snapshot(
                    db, disaster, user.id,
                    "Synthetic notification regression fixture",
                )

                def override_get_db():
                    yield db

                def override_get_current_user():
                    return user

                app.dependency_overrides[get_db] = override_get_db
                app.dependency_overrides[
                    get_current_user
                ] = override_get_current_user

                yield {
                    "db": db,
                    "user": user,
                    "disaster_id": disaster.id,
                }

            finally:
                app.dependency_overrides.pop(get_db, None)
                app.dependency_overrides.pop(
                    get_current_user, None
                )

                if db is not None:
                    db.close()

                transaction.rollback()

    finally:
        test_engine.dispose()


def request_payload(disaster_id):
    return {
        "disaster_id": disaster_id,
        "description": "Five citizens need emergency food",
        "location": "Test Location",
        "people_count": 5,
        "assistance_type": ["FOOD"],
        "latitude": 17.385,
        "longitude": 78.4867,
        "location_accuracy_m": 10,
        "location_source": "BROWSER_GPS",
        "location_confirmed": True,
        "location_captured_at": datetime.now(timezone.utc).isoformat(),
        "state": "Test State",
        "district": "Test District",
        "city": "Test City",
    }


def test_citizen_request_creates_notification(test_context):
    db = test_context["db"]
    user = test_context["user"]

    with TestClient(app) as client:
        response = client.post(
            "/relief-requests/",
            headers={"Idempotency-Key": "notification-api-create"},
            json=request_payload(test_context["disaster_id"]),
        )

    assert response.status_code == 201, response.text

    request_id = response.json()["id"]

    db.expire_all()

    saved_request = db.get(ReliefRequest, request_id)

    assert saved_request is not None

    notification = db.query(Notification).filter(
        Notification.request_id == request_id,
        Notification.user_id == user.id,
    ).one()

    assert notification.notification_type == "REQUEST_RECEIVED"
    assert notification.email_status == "NOT_REQUIRED"
    assert notification.is_read is False
    assert notification.event_key == (
        f"request_received:{request_id}:user:{user.id}"
    )

    notification_count = db.scalar(
        select(func.count(Notification.id)).where(
            Notification.request_id == request_id
        )
    )

    assert notification_count == 1


def test_notification_failure_rolls_back_request(test_context):
    db = test_context["db"]
    user_id = test_context["user"].id

    before_requests = db.scalar(
        select(func.count(ReliefRequest.id)).where(
            ReliefRequest.citizen_id == (
                select(Citizen.id)
                .where(Citizen.user_id == user_id)
                .scalar_subquery()
            )
        )
    )

    before_notifications = db.scalar(
        select(func.count(Notification.id)).where(
            Notification.user_id == user_id
        )
    )

    with patch(
        "app.api.routes.relief_requests."
        "record_request_received_notification",
        side_effect=RuntimeError("Simulated notification failure"),
    ):
        with TestClient(
            app,
            raise_server_exceptions=False,
        ) as client:
            response = client.post(
                "/relief-requests/",
                headers={"Idempotency-Key": "notification-api-rollback"},
                json=request_payload(test_context["disaster_id"]),
            )

    assert response.status_code == 500

    db.expire_all()

    after_requests = db.scalar(
        select(func.count(ReliefRequest.id)).where(
            ReliefRequest.citizen_id == (
                select(Citizen.id)
                .where(Citizen.user_id == user_id)
                .scalar_subquery()
            )
        )
    )

    after_notifications = db.scalar(
        select(func.count(Notification.id)).where(
            Notification.user_id == user_id
        )
    )

    assert after_requests == before_requests
    assert after_notifications == before_notifications


def test_volunteer_cannot_create_citizen_request(test_context):
    db = test_context["db"]

    volunteer = User(
        full_name="Notification API Test Volunteer",
        email="notification-api-volunteer@example.com",
        phone="9222222222",
        hashed_password="test-only-not-for-login",
        role="VOLUNTEER",
        is_active=True,
    )

    db.add(volunteer)
    db.flush()

    def override_volunteer():
        return volunteer

    app.dependency_overrides[
        get_current_user
    ] = override_volunteer

    with TestClient(app) as client:
        response = client.post(
            "/relief-requests/",
            headers={"Idempotency-Key": "notification-api-volunteer-denied"},
            json=request_payload(test_context["disaster_id"]),
        )

    assert response.status_code == 403, response.text

    notification_count = db.scalar(
        select(func.count(Notification.id)).where(
            Notification.user_id == volunteer.id
        )
    )

    assert notification_count == 0


def test_request_creation_does_not_send_smtp(test_context):
    with (
        patch("smtplib.SMTP_SSL") as smtp_ssl,
        patch("smtplib.SMTP") as smtp,
    ):
        with TestClient(app) as client:
            response = client.post(
                "/relief-requests/",
                headers={"Idempotency-Key": "notification-api-no-smtp"},
                json=request_payload(test_context["disaster_id"]),
            )

    assert response.status_code == 201, response.text

    smtp_ssl.assert_not_called()
    smtp.assert_not_called()
