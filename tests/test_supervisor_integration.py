from datetime import datetime, timezone
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.database.database import engine
from app.models.models import (
    User,
    Citizen,
    DisasterEvent,
    ReliefRequest,
    Allocation,
    ApprovalRequest,
    Shelter,
    Inventory,
    Notification,
)
from app.ai.agents.supervisor_agent import (
    analyze_supervisor_request,
)
from conftest import make_test_user


@pytest.fixture
def supervisor_context():
    # Use only the dedicated test database.
    test_url = engine.url.set(database="resqnet_test_db")

    test_engine = create_engine(test_url)
    db = None

    try:
        with test_engine.connect() as connection:
            transaction = connection.begin()

            try:
                actual_db = connection.exec_driver_sql(
                    "SELECT current_database()"
                ).scalar()

                assert actual_db == "resqnet_test_db"

                db = Session(
                    bind=connection,
                    join_transaction_mode="create_savepoint",
                )

                suffix = uuid4().hex[:12]

                coordinator = User(
                    full_name="Supervisor Test Coordinator",
                    email=f"supervisor-coord-{suffix}@example.com",
                    # Supervisor Test Coordinator
                    phone=f"91{int(suffix[:8], 16) % 100000000:08d}",
                    hashed_password="test-only-not-for-login",
                    role="RELIEF_COORDINATOR",
                    is_active=True,
                )

                citizen_user = User(
                    full_name="Supervisor Test Citizen",
                    email=f"supervisor-citizen-{suffix}@example.com",
                    # Supervisor Test Citizen
                    phone=f"92{int(suffix[:8], 16) % 100000000:08d}",
                    hashed_password="test-only-not-for-login",
                    role="CITIZEN",
                    is_active=True,
                )

                db.add_all([coordinator, citizen_user])
                db.flush()
                administrator = make_test_user(db, "ADMIN")

                citizen = Citizen(
                    user_id=citizen_user.id,
                    location="Supervisor Test Location",
                )
                db.add(citizen)

                disaster = DisasterEvent(
                    event_name="Supervisor Integration Disaster",
                    disaster_type="FLOOD",
                    affected_location="Supervisor Test Location",
                    severity="HIGH",
                    status="ACTIVE",
                    started_at=datetime.now(timezone.utc),
                    expected_end_at=datetime.now(timezone.utc) + timedelta(days=1),
                    supported_relief_categories=["SUPERVISOR_INTEGRATION_TEST_ONLY"],
                    latitude=17.385,
                    longitude=78.4867,
                    red_radius_km=5,
                    yellow_radius_km=10,
                    green_radius_km=20,
                )
                db.add(disaster)
                db.flush()
                from app.models.models import AffectedArea
                from app.services.disaster_operations import configuration_snapshot
                db.add(AffectedArea(
                    disaster_id=disaster.id,
                    name="Synthetic Supervisor Test Area",
                    severity="HIGH",
                    state="Test State",
                    district="Test District",
                    city="Test City",
                    status="ACTIVE",
                    created_by_id=coordinator.id,
                ))
                db.flush()
                configuration_snapshot(
                    db, disaster, coordinator.id,
                    "Synthetic Supervisor test area and zone snapshot",
                )

                request = ReliefRequest(
                    citizen_id=citizen.id,
                    disaster_id=disaster.id,
                    description="Five people need emergency food",
                    location="Supervisor Test Location",
                    people_count=5,
                    state="Test State",
                    district="Test District",
                    city="Test City",
                    latitude=17.385,
                    longitude=78.4867,
                    location_accuracy_m=20,
                    location_source="BROWSER_GPS",
                    location_confirmed=True,
                    location_captured_at=datetime.now(timezone.utc),
                    location_zone="RED",
                    location_uncertain=False,
                    assistance_type=[
                        "SUPERVISOR_INTEGRATION_TEST_ONLY"
                    ],
                )
                db.add(request)
                db.flush()

                yield {
                    "db": db,
                    "request_id": request.id,
                    "disaster_id": disaster.id,
                    "coordinator": coordinator,
                    "administrator": administrator,
                    "citizen": citizen_user,
                }

            finally:
                if db is not None:
                    db.close()

                transaction.rollback()

    finally:
        test_engine.dispose()


def snapshot(db):
    return {
        "allocations": db.scalar(
            select(func.count()).select_from(Allocation)
        ),
        "approvals": db.scalar(
            select(func.count()).select_from(ApprovalRequest)
        ),
        "notifications": db.scalar(
            select(func.count()).select_from(Notification)
        ),
        "shelters": {
            item.id: item.current_occupancy
            for item in db.scalars(select(Shelter)).all()
        },
        "inventory": {
            item.id: (
                item.available_quantity,
                item.reserved_quantity,
            )
            for item in db.scalars(select(Inventory)).all()
        },
    }


def test_real_supervisor_workflow_is_read_only(supervisor_context, monkeypatch):
    db = supervisor_context["db"]
    monkeypatch.setattr(
        "app.services.retrieval_service.generate_query_embedding",
        lambda query: [0.0] * 2048,
    )

    before = snapshot(db)

    result = analyze_supervisor_request(
        db=db,
        request_id=supervisor_context["request_id"],
        current_user=supervisor_context["coordinator"],
    )

    assert result.request_id == supervisor_context["request_id"]
    assert result.request_status == "SUBMITTED"

    assert result.location is not None
    assert result.shelter.request_id == result.request_id
    assert result.resource.request_id == result.request_id
    assert result.volunteer.request_id == result.request_id
    assert result.allocation.request_id == result.request_id

    # The Supervisor always invokes policy retrieval for applicable evidence;
    # without reviewed evidence, it returns a safe manual-review result.
    assert result.policy is not None
    assert result.policy.evidence_found is False

    assert result.requires_human_approval is True
    assert result.allocation_created is False
    assert result.inventory_reserved is False
    assert result.notification_sent is False

    assert result.allocation.resources == []
    assert "policy_evidence" in result.missing_information

    db.expire_all()

    assert snapshot(db) == before


def test_real_citizen_access_rejected(supervisor_context):
    db = supervisor_context["db"]

    before = snapshot(db)

    with pytest.raises(PermissionError):
        analyze_supervisor_request(
            db=db,
            request_id=supervisor_context["request_id"],
            current_user=supervisor_context["citizen"],
        )

    db.expire_all()

    assert snapshot(db) == before


def test_real_missing_request_rejected(supervisor_context):
    db = supervisor_context["db"]

    missing_id = db.scalar(
        select(func.coalesce(func.max(ReliefRequest.id), 0))
    ) + 1000000

    with pytest.raises(ValueError, match="not found"):
        analyze_supervisor_request(
            db=db,
            request_id=missing_id,
            current_user=supervisor_context["coordinator"],
        )
from contextlib import contextmanager

from fastapi.testclient import TestClient

from app.main import app
from app.database.db import get_db
from conftest import session_bearer_headers


@contextmanager
def supervisor_http_client(db, user):
    """
    Override authentication and database dependencies
    for HTTP tests only.

    Restore previous overrides after each test.
    """
    previous_overrides = app.dependency_overrides.copy()

    def override_get_db():
        yield db

    try:
        app.dependency_overrides[get_db] = override_get_db

        with TestClient(app) as client:
            client.headers.update(session_bearer_headers(db, user))
            yield client

    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous_overrides)


def test_supervisor_api_coordinator_success(supervisor_context, monkeypatch):
    db = supervisor_context["db"]
    request_id = supervisor_context["request_id"]
    coordinator = supervisor_context["coordinator"]
    monkeypatch.setattr(
        "app.services.retrieval_service.generate_query_embedding",
        lambda query: [0.0] * 2048,
    )

    before = snapshot(db)

    with supervisor_http_client(db, coordinator) as client:
        response = client.post(
            "/ai/supervisor/analyze",
            json={"request_id": request_id},
        )

    assert response.status_code == 200, response.text

    data = response.json()

    assert data["request_id"] == request_id
    assert data["request_status"] == "SUBMITTED"

    assert data["location"] is not None
    assert data["shelter"]["request_id"] == request_id
    assert data["resource"]["request_id"] == request_id
    assert data["volunteer"]["request_id"] == request_id
    assert data["allocation"]["request_id"] == request_id

    assert data["policy"] is not None
    assert data["policy"]["evidence_found"] is False
    assert data["requires_human_approval"] is True
    assert data["allocation_created"] is False
    assert data["inventory_reserved"] is False
    assert data["notification_sent"] is False

    db.expire_all()

    assert snapshot(db) == before


def test_supervisor_api_citizen_forbidden(supervisor_context):
    db = supervisor_context["db"]
    citizen = supervisor_context["citizen"]
    request_id = supervisor_context["request_id"]

    before = snapshot(db)

    with supervisor_http_client(db, citizen) as client:
        response = client.post(
            "/ai/supervisor/analyze",
            json={"request_id": request_id},
        )

    assert response.status_code == 403, response.text

    db.expire_all()

    assert snapshot(db) == before


def test_supervisor_api_missing_request_404(supervisor_context):
    db = supervisor_context["db"]
    coordinator = supervisor_context["coordinator"]

    missing_id = db.scalar(
        select(func.coalesce(func.max(ReliefRequest.id), 0))
    ) + 1000000

    with supervisor_http_client(db, coordinator) as client:
        response = client.post(
            "/ai/supervisor/analyze",
            json={"request_id": missing_id},
        )

    assert response.status_code == 404, response.text
    assert response.json()["detail"] == (
        "Relief request not found"
    )


def test_supervisor_api_invalid_input_422(supervisor_context):
    db = supervisor_context["db"]
    coordinator = supervisor_context["coordinator"]
    request_id = supervisor_context["request_id"]

    invalid_payloads = [
        {"request_id": -1},
        {
            "request_id": request_id,
            "requested_quantities": {"40": -5},
        },
        {
            "request_id": request_id,
            "policy_document_id": 5,
        },
        {
            "request_id": request_id,
            "policy_question": "What policy applies?",
        },
    ]

    with supervisor_http_client(db, coordinator) as client:
        for payload in invalid_payloads:
            response = client.post(
                "/ai/supervisor/analyze",
                json=payload,
            )

            assert response.status_code == 422, (
                f"Payload: {payload}\n"
                f"Response: {response.text}"
            )
