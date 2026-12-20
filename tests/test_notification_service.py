
import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.database.database import engine
from database_safety import assert_application_test_database
from datetime import datetime

from app.models.models import (
    User,
    Citizen,
    DisasterEvent,
    ReliefRequest,
    Notification,
)
from app.services.notification_service import (
    create_notification,
    validate_citizen_notification_recipient,record_request_received_notification,
)


@pytest.fixture
def db():
    assert_application_test_database(engine)

    test_engine = create_engine(
        engine.url.set(database="resqnet_test_db")
    )

    connection = test_engine.connect()
    transaction = None
    session = None

    try:
        assert connection.execute(
            text("SELECT current_database()")
        ).scalar_one() == "resqnet_test_db"

        # The database must already have the migration applied.
        assert connection.execute(
            text(
                "SELECT to_regclass('public.notifications')"
            )
        ).scalar_one() == "notifications"

        # SQLAlchemy 2.x may have autobegun a transaction
        # during the checks above.
        connection.rollback()

        transaction = connection.begin()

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


@pytest.fixture
def active_user(db):
    suffix = uuid.uuid4().hex[:12]

    user = User(
        full_name="Notification Test User",
        email=f"notification_{suffix}@example.com",
        phone=f"9{suffix[:9]}",
        hashed_password="test-only-not-a-real-password",
        role="CITIZEN",
        is_active=True,
    )

    db.add(user)
    db.flush()

    return user


def test_create_notification_without_email(db, active_user):
    notification = create_notification(
        db,
        user_id=active_user.id,
        event_key=f"test:{uuid.uuid4()}",
        notification_type="REQUEST_UPDATE",
        title="Request Received",
        message="Your relief request was received.",
        send_email=False,
    )

    assert notification.id is not None
    assert notification.user_id == active_user.id
    assert notification.email_status == "NOT_REQUIRED"
    assert notification.is_read is False


def test_create_notification_with_pending_email(db, active_user):
    notification = create_notification(
        db,
        user_id=active_user.id,
        event_key=f"test:{uuid.uuid4()}",
        notification_type="REQUEST_UPDATE",
        title="Request Received",
        message="Your relief request was received.",
        send_email=True,
    )

    assert notification.email_status == "PENDING"
    assert notification.sent_at is None


def test_duplicate_event_returns_existing_notification(db, active_user):
    event_key = f"duplicate:{uuid.uuid4()}"

    first = create_notification(
        db,
        user_id=active_user.id,
        event_key=event_key,
        notification_type="REQUEST_UPDATE",
        title="First Notification",
        message="Original message",
    )

    second = create_notification(
        db,
        user_id=active_user.id,
        event_key=event_key,
        notification_type="REQUEST_UPDATE",
        title="Second Notification",
        message="Different message",
    )

    assert second.id == first.id

    count = (
        db.query(Notification)
        .filter(Notification.event_key == event_key)
        .count()
    )

    assert count == 1


def test_reject_nonexistent_recipient(db):
    with pytest.raises(ValueError):
        create_notification(
            db,
            user_id=-999999,
            event_key=f"missing:{uuid.uuid4()}",
            notification_type="REQUEST_UPDATE",
            title="Test",
            message="Test message",
        )


def test_reject_inactive_recipient(db, active_user):
    active_user.is_active = False
    db.flush()

    with pytest.raises(ValueError):
        create_notification(
            db,
            user_id=active_user.id,
            event_key=f"inactive:{uuid.uuid4()}",
            notification_type="REQUEST_UPDATE",
            title="Test",
            message="Test message",
        )


def test_reject_invalid_event_key(db, active_user):
    with pytest.raises(ValueError):
        create_notification(
            db,
            user_id=active_user.id,
            event_key=" ",
            notification_type="REQUEST_UPDATE",
            title="Test",
            message="Test message",
        )


def test_reject_empty_title(db, active_user):
    with pytest.raises(ValueError):
        create_notification(
            db,
            user_id=active_user.id,
            event_key=f"title:{uuid.uuid4()}",
            notification_type="REQUEST_UPDATE",
            title=" ",
            message="Test message",
        )


def test_reject_invalid_relief_request(db, active_user):
    with pytest.raises(ValueError):
        create_notification(
            db,
            user_id=active_user.id,
            event_key=f"request:{uuid.uuid4()}",
            notification_type="REQUEST_UPDATE",
            title="Test",
            message="Test message",
            request_id=-999999,
        )

def test_duplicate_event_rejects_different_recipient(
    db,
    active_user,
):
    suffix = uuid.uuid4().hex[:12]

    other_user = User(
        full_name="Second Notification Test User",
        email=f"notification_other_{suffix}@example.com",
        phone=f"8{suffix[:9]}",
        hashed_password="test-only-not-a-real-password",
        role="CITIZEN",
        is_active=True,
    )

    db.add(other_user)
    db.flush()

    event_key = f"recipient-security:{uuid.uuid4()}"

    first = create_notification(
        db,
        user_id=active_user.id,
        event_key=event_key,
        notification_type="REQUEST_UPDATE",
        title="Request Received",
        message="Your request was received.",
    )

    with pytest.raises(
        ValueError,
        match="different recipient",
    ):
        create_notification(
            db,
            user_id=other_user.id,
            event_key=event_key,
            notification_type="REQUEST_UPDATE",
            title="Request Received",
            message="Your request was received.",
        )

    assert first.user_id == active_user.id

    count = (
        db.query(Notification)
        .filter(Notification.event_key == event_key)
        .count()
    )

    assert count == 1



@pytest.fixture
def citizen_relief_request(db, active_user):
    """
    Create a temporary citizen profile, disaster,
    and relief request in resqnet_test_db.
    """

    citizen = Citizen(
        user_id=active_user.id,
        location="Test Location",
        address="Test Address",
    )

    db.add(citizen)
    db.flush()

    disaster = DisasterEvent(
        event_name="Notification Authorization Test",
        disaster_type="FLOOD",
        description="Test-only disaster",
        affected_location="Test Location",
        severity="MEDIUM",
        status="ACTIVE",
        started_at=datetime.now(),
    )

    db.add(disaster)
    db.flush()

    relief_request = ReliefRequest(
        citizen_id=citizen.id,
        disaster_id=disaster.id,
        description="Test relief request",
        location="Test Location",
        people_count=2,
        assistance_type=["FOOD"],
        priority="MEDIUM",
        status="PENDING",
    )

    db.add(relief_request)
    db.flush()

    return relief_request


def test_citizen_can_access_own_notification(
    db,
    active_user,
    citizen_relief_request,
):
    validate_citizen_notification_recipient(
        db,
        user_id=active_user.id,
        request_id=citizen_relief_request.id,
    )

    print("Citizen Own Request Authorization: PASS")


def test_citizen_cannot_access_another_request(
    db,
    active_user,
    citizen_relief_request,
):
    suffix = uuid.uuid4().hex[:12]

    other_user = User(
        full_name="Unauthorized Citizen",
        email=f"unauthorized_{suffix}@example.com",
        phone=f"7{suffix[:9]}",
        hashed_password="test-only-not-a-real-password",
        role="CITIZEN",
        is_active=True,
    )

    db.add(other_user)
    db.flush()

    with pytest.raises(
        ValueError,
        match="does not own",
    ):
        validate_citizen_notification_recipient(
            db,
            user_id=other_user.id,
            request_id=citizen_relief_request.id,
        )


def test_non_citizen_rejected(
    db,
    active_user,
    citizen_relief_request,
):
    active_user.role = "VOLUNTEER"
    db.flush()

    with pytest.raises(
        ValueError,
        match="not a citizen",
    ):
        validate_citizen_notification_recipient(
            db,
            user_id=active_user.id,
            request_id=citizen_relief_request.id,
        )



def test_record_request_received_notification(
    db,
    active_user,
    citizen_relief_request,
):
    notification = record_request_received_notification(
        db,
        user_id=active_user.id,
        request_id=citizen_relief_request.id,
    )

    assert notification.id is not None
    assert notification.user_id == active_user.id
    assert notification.request_id == citizen_relief_request.id

    assert notification.notification_type == (
        "REQUEST_RECEIVED"
    )

    assert notification.email_status == "NOT_REQUIRED"
    assert notification.sent_at is None
    assert notification.is_read is False


def test_request_received_notification_is_idempotent(
    db,
    active_user,
    citizen_relief_request,
):
    first = record_request_received_notification(
        db,
        user_id=active_user.id,
        request_id=citizen_relief_request.id,
    )

    second = record_request_received_notification(
        db,
        user_id=active_user.id,
        request_id=citizen_relief_request.id,
    )

    assert first.id == second.id

    count = (
        db.query(Notification)
        .filter(
            Notification.event_key == first.event_key
        )
        .count()
    )

    assert count == 1


def test_request_received_rejects_wrong_citizen(
    db,
    citizen_relief_request,
):
    suffix = uuid.uuid4().hex[:12]

    unauthorized_user = User(
        full_name="Unauthorized Notification User",
        email=f"unauthorized_notif_{suffix}@example.com",
        phone=f"6{suffix[:9]}",
        hashed_password="test-only-not-a-real-password",
        role="CITIZEN",
        is_active=True,
    )

    db.add(unauthorized_user)
    db.flush()

    with pytest.raises(
        ValueError,
        match="does not own",
    ):
        record_request_received_notification(
            db,
            user_id=unauthorized_user.id,
            request_id=citizen_relief_request.id,
        )
