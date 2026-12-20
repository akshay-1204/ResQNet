
import uuid
from datetime import datetime
from unittest.mock import patch

import pytest

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.database.database import engine
from database_safety import assert_application_test_database

from app.models.models import (
    User,
    Citizen,
    DisasterEvent,
    ReliefRequest,
    Notification,
    Allocation,
)

from app.ai.agents.notification_agent import (
    build_notification_graph,
    analyze_notification_request,
)


@pytest.fixture
def db():
    """
    Use only resqnet_test_db.

    All changes are rolled back after each test.
    """

    assert_application_test_database(engine)

    test_engine = create_engine(
        engine.url.set(database="resqnet_test_db")
    )

    connection = test_engine.connect()
    transaction = None
    session = None

    try:
        transaction = connection.begin()

        database = connection.execute(
            text("SELECT current_database()")
        ).scalar_one()

        assert database == "resqnet_test_db"

        session = Session(
            bind=connection,
            join_transaction_mode="create_savepoint",
        )

        yield session

    finally:
        if session is not None:
            session.close()

        if transaction is not None and transaction.is_active:
            transaction.rollback()

        connection.close()
        test_engine.dispose()


def create_test_user(db, role="CITIZEN"):
    unique = uuid.uuid4()

    user = User(
        full_name="Notification Agent Test User",
        email=f"agent_{unique.hex}@example.com",
        phone=f"9{unique.int % 1000000000:09d}",
        hashed_password="test-only-not-real-password",
        role=role,
        is_active=True,
    )

    db.add(user)
    db.flush()

    return user


@pytest.fixture
def citizen_request(db):
    """
    Create an authorized citizen and relief request.
    """

    user = create_test_user(db)

    citizen = Citizen(
        user_id=user.id,
        location="Test Location",
        address="Test Address",
    )

    db.add(citizen)
    db.flush()

    disaster = DisasterEvent(
        event_name="Notification Agent Test Flood",
        disaster_type="FLOOD",
        description="Test-only disaster",
        affected_location="Test Location",
        severity="MEDIUM",
        status="ACTIVE",
        started_at=datetime.now(),
    )

    db.add(disaster)
    db.flush()

    request = ReliefRequest(
        citizen_id=citizen.id,
        disaster_id=disaster.id,
        description="Need food and water",
        location="Test Location",
        people_count=3,
        assistance_type=["FOOD", "WATER"],
        priority="MEDIUM",
        status="PENDING",
    )

    db.add(request)
    db.flush()

    return user, request


def test_notification_graph_compiles(db):
    graph = build_notification_graph(db)

    nodes = set(graph.get_graph().nodes.keys())

    assert "load_request" in nodes
    assert "validate_recipient" in nodes
    assert "prepare_notification" in nodes


def test_authorized_citizen_gets_draft(
    db,
    citizen_request,
):
    user, request = citizen_request

    result = analyze_notification_request(
        db,
        request_id=request.id,
        user_id=user.id,
        notification_type="REQUEST_RECEIVED",
    )

    assert result.authorized_recipient is True
    assert result.notification_draft is not None

    draft = result.notification_draft

    assert draft.user_id == user.id
    assert draft.request_id == request.id
    assert draft.recipient_email == user.email

    assert draft.notification_type == "REQUEST_RECEIVED"
    assert draft.request_status == "PENDING"

    assert str(request.id) in draft.message

    # The agent prepares a draft only. Dispatch/event verification belongs to
    # the separate notification service after a committed operational event.
    assert result.requires_event_verification is False
    assert result.email_sent is False
    assert result.notification_saved is False

    assert result.missing_information == []


def test_other_citizen_cannot_access_request(
    db,
    citizen_request,
):
    owner, request = citizen_request

    other_user = create_test_user(db)

    with pytest.raises(
        ValueError,
        match="does not own",
    ):
        analyze_notification_request(
            db,
            request_id=request.id,
            user_id=other_user.id,
            notification_type="REQUEST_RECEIVED",
        )


def test_volunteer_role_is_rejected(
    db,
    citizen_request,
):
    user, request = citizen_request

    user.role = "VOLUNTEER"
    db.flush()

    with pytest.raises(
        ValueError,
        match="not a citizen",
    ):
        analyze_notification_request(
            db,
            request_id=request.id,
            user_id=user.id,
            notification_type="REQUEST_RECEIVED",
        )


def test_unverified_event_type_is_rejected(
    db,
    citizen_request,
):
    user, request = citizen_request

    with pytest.raises(
        ValueError,
        match="not backed by a committed operational record",
    ):
        analyze_notification_request(
            db,
            request_id=request.id,
            user_id=user.id,
            notification_type="ALLOCATION_APPROVED",
        )


def test_agent_does_not_save_or_send(
    db,
    citizen_request,
):
    user, request = citizen_request

    before_notifications = (
        db.query(Notification).count()
    )

    before_allocations = (
        db.query(Allocation).count()
    )

    with patch(
        "app.utils.email.send_welcome_email"
    ) as welcome_mock, patch(
        "app.utils.email.send_disaster_alert_email"
    ) as alert_mock:

        result = analyze_notification_request(
            db,
            request_id=request.id,
            user_id=user.id,
            notification_type="REQUEST_RECEIVED",
        )

        welcome_mock.assert_not_called()
        alert_mock.assert_not_called()

    after_notifications = (
        db.query(Notification).count()
    )

    after_allocations = (
        db.query(Allocation).count()
    )

    assert before_notifications == after_notifications
    assert before_allocations == after_allocations

    assert result.email_sent is False
    assert result.notification_saved is False
