from datetime import datetime, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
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
)


@pytest.fixture
def status_context():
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

                suffix = uuid4().hex[:10]
                phone_part = int(suffix[:8], 16) % 100000000

                coordinator = User(
                    full_name="Status Test Coordinator",
                    email=f"status-coord-{suffix}@example.com",
                    phone=f"91{phone_part:08d}",
                    hashed_password="test-only-not-for-login",
                    role="RELIEF_COORDINATOR",
                    is_active=True,
                )

                citizen_user = User(
                    full_name="Status Test Citizen",
                    email=f"status-citizen-{suffix}@example.com",
                    phone=f"92{phone_part:08d}",
                    hashed_password="test-only-not-for-login",
                    role="CITIZEN",
                    is_active=True,
                )

                db.add_all([coordinator, citizen_user])
                db.flush()

                citizen = Citizen(
                    user_id=citizen_user.id,
                    location="Test Location",
                )
                db.add(citizen)

                disaster = DisasterEvent(
                    event_name="Status Protection Test",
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
                    supported_relief_categories=["FOOD", "WATER", "RESCUE", "SHELTER"],
                )
                db.add(disaster)
                db.flush()

                db.add(AffectedArea(
                    disaster_id=disaster.id,
                    name="Synthetic test area",
                    severity="HIGH",
                    state="Test State",
                    district="Test District",
                    city="Test City",
                    status="ACTIVE",
                    created_by_id=coordinator.id,
                ))
                db.flush()
                from app.services.disaster_operations import configuration_snapshot
                configuration_snapshot(
                    db, disaster, coordinator.id,
                    "Synthetic regression fixture zone configuration",
                )

                relief_request = ReliefRequest(
                    citizen_id=citizen.id,
                    disaster_id=disaster.id,
                    description="Five people require food",
                    location="Test Location",
                    people_count=5,
                    assistance_type=["FOOD"],
                )
                db.add(relief_request)
                db.flush()

                def override_get_db():
                    yield db

                def override_coordinator():
                    return coordinator

                app.dependency_overrides[get_db] = override_get_db
                app.dependency_overrides[
                    get_current_user
                ] = override_coordinator

                yield {
                    "db": db,
                    "request_id": relief_request.id,
                    "coordinator": coordinator,
                    "citizen": citizen_user,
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


@pytest.mark.parametrize(
    "protected_status",
    ["APPROVED", "ALLOCATED", "COMPLETED"],
)
def test_protected_status_rejected(
    status_context,
    protected_status,
):
    db = status_context["db"]
    request_id = status_context["request_id"]

    with TestClient(app) as client:
        response = client.patch(
            f"/relief-requests/{request_id}/status",
            json={"status": protected_status, "reason": "Synthetic status protection test"},
        )

    assert response.status_code == 409, response.text

    db.expire_all()

    saved_request = db.get(ReliefRequest, request_id)

    assert saved_request is not None
    assert saved_request.status == "SUBMITTED"


def test_under_review_status_allowed(status_context):
    db = status_context["db"]
    request_id = status_context["request_id"]

    with TestClient(app) as client:
        response = client.patch(
            f"/relief-requests/{request_id}/status",
            json={"status": "UNDER_REVIEW", "reason": "Synthetic manual review test"},
        )

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "MANUAL_REVIEW"

    db.expire_all()

    saved_request = db.get(ReliefRequest, request_id)

    assert saved_request.status == "MANUAL_REVIEW"


def test_citizen_cannot_update_request_status(status_context):
    db = status_context["db"]
    request_id = status_context["request_id"]
    citizen = status_context["citizen"]

    def override_citizen():
        return citizen

    app.dependency_overrides[
        get_current_user
    ] = override_citizen

    with TestClient(app) as client:
        response = client.patch(
            f"/relief-requests/{request_id}/status",
            json={"status": "UNDER_REVIEW", "reason": "Synthetic unauthorized status test"},
        )

    assert response.status_code == 403, response.text

    db.expire_all()

    saved_request = db.get(ReliefRequest, request_id)

    assert saved_request.status == "SUBMITTED"
from datetime import datetime, timezone
from uuid import uuid4

from app.models.models import Allocation, ApprovalRequest


def _prepare_approved_allocation(status_context, with_approval=True):
    db = status_context["db"]
    request_id = status_context["request_id"]
    coordinator = status_context["coordinator"]

    request = db.get(ReliefRequest, request_id)
    request.status = "APPROVED"

    payload = {
        "request_id": request_id,
        "shelter_id": None,
        "volunteer_id": None,
        "allocation_details": {
            "food_note": "Test description only (20); no inventory reserved",
            "water_note": "Test description only (40); no inventory reserved",
        },
    }

    if with_approval:
        db.add(
            ApprovalRequest(
                workflow_id=f"allocation-test-{uuid4().hex}",
                request_id=request_id,
                approval_type="ALLOCATION",
                proposed_plan={
                    "shelter_id": payload["shelter_id"],
                    "volunteer_id": payload["volunteer_id"],
                    "allocation_details": payload["allocation_details"],
                },
                decision="APPROVED",
                approved_by=coordinator.id,
                decided_at=datetime.now(timezone.utc),
            )
        )

    db.flush()
    return payload


def test_allocation_without_human_approval_rejected(status_context):
    db = status_context["db"]
    payload = _prepare_approved_allocation(
        status_context,
        with_approval=False,
    )

    before = db.query(Allocation).count()

    with TestClient(app) as client:
        response = client.post("/allocations/", json=payload)

    assert response.status_code == 409, response.text

    db.expire_all()
    assert db.query(Allocation).count() == before
    assert db.get(ReliefRequest, payload["request_id"]).status == "APPROVED"


def test_allocation_matching_approved_plan_succeeds(status_context):
    db = status_context["db"]
    payload = _prepare_approved_allocation(status_context)

    with TestClient(app) as client:
        response = client.post("/allocations/", json=payload)

    assert response.status_code == 201, response.text

    data = response.json()

    assert data["request_id"] == payload["request_id"]
    assert data["allocation_details"] == payload["allocation_details"]
    assert data["approved_by"] == status_context["coordinator"].id

    db.expire_all()

    assert db.get(ReliefRequest, payload["request_id"]).status == "ALLOCATED"
    assert (
        db.query(Allocation)
        .filter(Allocation.request_id == payload["request_id"])
        .count()
        == 1
    )


def test_allocation_plan_mismatch_rejected(status_context):
    db = status_context["db"]
    payload = _prepare_approved_allocation(status_context)

    payload["allocation_details"]["food_note"] = "Modified description"

    before = db.query(Allocation).count()

    with TestClient(app) as client:
        response = client.post("/allocations/", json=payload)

    assert response.status_code == 409, response.text
    assert (
        response.json()["detail"]
        == "Allocation does not match a human-approved plan"
    )

    db.expire_all()

    assert db.query(Allocation).count() == before
    assert db.get(ReliefRequest, payload["request_id"]).status == "APPROVED"


def test_duplicate_allocation_rejected(status_context):
    db = status_context["db"]
    payload = _prepare_approved_allocation(status_context)

    with TestClient(app) as client:
        first = client.post("/allocations/", json=payload)
        assert first.status_code == 201, first.text

        second = client.post("/allocations/", json=payload)

    assert second.status_code == 409, second.text

    db.expire_all()

    assert (
        db.query(Allocation)
        .filter(Allocation.request_id == payload["request_id"])
        .count()
        == 1
    )


def test_citizen_cannot_create_allocation(status_context):
    db = status_context["db"]
    payload = _prepare_approved_allocation(status_context)
    citizen = status_context["citizen"]

    def override_citizen():
        return citizen

    app.dependency_overrides[get_current_user] = override_citizen

    before = db.query(Allocation).count()

    with TestClient(app) as client:
        response = client.post("/allocations/", json=payload)

    assert response.status_code == 403, response.text

    db.expire_all()

    assert db.query(Allocation).count() == before
    assert db.get(ReliefRequest, payload["request_id"]).status == "APPROVED"


def test_allocation_cannot_be_modified_without_new_approval(
    status_context,
):
    db = status_context["db"]
    payload = _prepare_approved_allocation(status_context)

    with TestClient(app) as client:
        created = client.post("/allocations/", json=payload)

        assert created.status_code == 201, created.text

        allocation_id = created.json()["id"]

        modified = client.put(
            f"/allocations/{allocation_id}",
            json={
                "allocation_details": {
                    "food_note": "Test description only (100); no inventory reserved",
                    "water_note": "Test description only (40); no inventory reserved",
                }
            },
        )

    assert modified.status_code == 409, modified.text

    db.expire_all()

    saved_allocation = db.get(Allocation, allocation_id)

    assert saved_allocation.allocation_details == {
        "food_note": "Test description only (20); no inventory reserved",
        "water_note": "Test description only (40); no inventory reserved",
    }


def test_non_allocation_approval_cannot_approve_relief_request(
    status_context,
):
    db = status_context["db"]
    request_id = status_context["request_id"]

    approval = ApprovalRequest(
        workflow_id=f"policy-review-{uuid4().hex}",
        request_id=request_id,
        approval_type="POLICY_REVIEW",
        proposed_plan={"review": "Policy document checked"},
        decision="PENDING",
    )

    db.add(approval)
    db.flush()

    with TestClient(app) as client:
        response = client.patch(
            f"/approvals/{approval.id}/decision",
            json={
                "decision": "APPROVED",
                "remarks": "Policy review completed",
            },
        )

    assert response.status_code == 200, response.text
    assert response.json()["decision"] == "APPROVED"

    db.expire_all()

    saved_request = db.get(ReliefRequest, request_id)

    # Approving a policy review must not authorize
    # relief allocation or change the request status.
    assert saved_request.status == "SUBMITTED"


def test_malformed_allocation_approval_plan_rejected(
    status_context,
):
    db = status_context["db"]
    request_id = status_context["request_id"]

    before = db.query(ApprovalRequest).count()

    with TestClient(app) as client:
        response = client.post(
            "/approvals/",
            json={
                "workflow_id": f"invalid-plan-{uuid4().hex}",
                "request_id": request_id,
                "approval_type": "ALLOCATION",
                "proposed_plan": "approve everything",
            },
        )

    assert response.status_code == 422, response.text

    db.expire_all()

    assert db.query(ApprovalRequest).count() == before


def test_complete_human_approval_to_allocation_workflow(
    status_context,
):
    db = status_context["db"]
    request_id = status_context["request_id"]
    coordinator = status_context["coordinator"]

    proposed_plan = {
        "shelter_id": None,
        "volunteer_id": None,
        "allocation_details": {
            "food_note": "Test description only (20); no inventory reserved",
            "water_note": "Test description only (40); no inventory reserved",
        },
    }

    with TestClient(app) as client:

        # Step 1: Create a pending approval proposal.
        created = client.post(
            "/approvals/",
            json={
                "workflow_id": f"e2e-{uuid4().hex}",
                "request_id": request_id,
                "approval_type": "ALLOCATION",
                "proposed_plan": proposed_plan,
            },
        )

        assert created.status_code == 201, created.text

        approval_id = created.json()["id"]

        assert created.json()["decision"] == "PENDING"

        # Step 2: Allocation must be blocked before approval.
        before_approval = client.post(
            "/allocations/",
            json={
                "request_id": request_id,
                **proposed_plan,
            },
        )

        assert before_approval.status_code == 409, (
            before_approval.text
        )

        # Step 3: Coordinator records human approval.
        decision = client.patch(
            f"/approvals/{approval_id}/decision",
            json={
                "decision": "APPROVED",
                "remarks": "Reviewed and approved for allocation",
            },
        )

        assert decision.status_code == 200, decision.text
        assert decision.json()["decision"] == "APPROVED"
        assert decision.json()["approved_by"] == coordinator.id

        db.expire_all()

        assert (
            db.get(ReliefRequest, request_id).status
            == "APPROVED"
        )

        # Step 4: Reject a second decision.
        repeated_decision = client.patch(
            f"/approvals/{approval_id}/decision",
            json={"decision": "REJECTED"},
        )

        assert repeated_decision.status_code == 409, (
            repeated_decision.text
        )

        # Step 5: Create the matching approved allocation.
        allocated = client.post(
            "/allocations/",
            json={
                "request_id": request_id,
                **proposed_plan,
            },
        )

        assert allocated.status_code == 201, allocated.text

        data = allocated.json()

        assert data["request_id"] == request_id
        assert data["approved_by"] == coordinator.id
        assert (
            data["allocation_details"]
            == proposed_plan["allocation_details"]
        )

        # Step 6: Prevent a repeated allocation.
        duplicate = client.post(
            "/allocations/",
            json={
                "request_id": request_id,
                **proposed_plan,
            },
        )

        assert duplicate.status_code == 409, duplicate.text

    db.expire_all()

    assert db.get(ReliefRequest, request_id).status == "ALLOCATED"

    assert (
        db.query(Allocation)
        .filter(Allocation.request_id == request_id)
        .count()
        == 1
    )

    saved_approval = db.get(ApprovalRequest, approval_id)

    assert saved_approval.decision == "APPROVED"
    assert saved_approval.approved_by == coordinator.id

    from app.models.models import AuditLog

    db.expire_all()

    approval_logs = (
        db.query(AuditLog)
        .filter(
            AuditLog.action == "APPROVAL_DECIDED",
            AuditLog.entity_type == "ApprovalRequest",
            AuditLog.entity_id == approval_id,
        )
        .all()
    )

    assert len(approval_logs) == 1
    assert approval_logs[0].user_id == coordinator.id
    assert "APPROVED" in approval_logs[0].description

    allocation_id = (
        db.query(Allocation.id)
        .filter(Allocation.request_id == request_id)
        .scalar()
    )

    creation_logs = (
        db.query(AuditLog)
        .filter(
            AuditLog.action == "ALLOCATION_CREATED",
            AuditLog.entity_type == "Allocation",
            AuditLog.entity_id == allocation_id,
        )
        .all()
    )

    assert len(creation_logs) == 1
    assert creation_logs[0].user_id == coordinator.id


def test_invalid_allocation_status_rejected(status_context):
    db = status_context["db"]
    payload = _prepare_approved_allocation(status_context)

    with TestClient(app) as client:
        created = client.post(
            "/allocations/",
            json=payload,
        )

        assert created.status_code == 201, created.text
        allocation_id = created.json()["id"]
        original_status = created.json()["status"]

        response = client.patch(
            f"/allocations/{allocation_id}/status",
            json={"status": "INVALID_STATUS"},
        )

    assert response.status_code == 422, response.text

    db.expire_all()

    saved = db.get(Allocation, allocation_id)
    assert saved.status == original_status


def test_allocation_cannot_skip_in_progress(status_context):
    db = status_context["db"]
    payload = _prepare_approved_allocation(status_context)

    with TestClient(app) as client:
        created = client.post(
            "/allocations/",
            json=payload,
        )

        assert created.status_code == 201, created.text
        allocation_id = created.json()["id"]

        assert created.json()["status"] == "APPROVED"

        response = client.patch(
            f"/allocations/{allocation_id}/status",
            json={"status": "COMPLETED"},
        )

    # Cannot complete an allocation before it is IN_PROGRESS.
    assert response.status_code == 409, response.text

    db.expire_all()

    saved = db.get(Allocation, allocation_id)
    assert saved.status == "APPROVED"


def test_allocation_valid_lifecycle_and_terminal_state(
    status_context,
):
    db = status_context["db"]
    payload = _prepare_approved_allocation(status_context)

    with TestClient(app) as client:

        created = client.post(
            "/allocations/",
            json=payload,
        )

        assert created.status_code == 201, created.text

        allocation_id = created.json()["id"]
        assert created.json()["status"] == "APPROVED"

        # Valid: APPROVED -> IN_PROGRESS
        started = client.patch(
            f"/allocations/{allocation_id}/status",
            json={"status": "IN_PROGRESS"},
        )

        assert started.status_code == 200, started.text
        assert started.json()["status"] == "IN_PROGRESS"

        # Valid: IN_PROGRESS -> COMPLETED
        completed = client.patch(
            f"/allocations/{allocation_id}/status",
            json={"status": "COMPLETED"},
        )

        assert completed.status_code == 200, completed.text
        assert completed.json()["status"] == "COMPLETED"

        # Invalid: COMPLETED -> IN_PROGRESS
        reopened = client.patch(
            f"/allocations/{allocation_id}/status",
            json={"status": "IN_PROGRESS"},
        )

        assert reopened.status_code == 409, reopened.text

        # Invalid: COMPLETED -> CANCELLED
        cancelled = client.patch(
            f"/allocations/{allocation_id}/status",
            json={"status": "CANCELLED"},
        )

        assert cancelled.status_code == 409, cancelled.text

    db.expire_all()

    saved = db.get(Allocation, allocation_id)

    assert saved.status == "COMPLETED"


def test_shelter_rejects_group_exceeding_capacity(
    status_context,
):
    from app.models.models import Shelter

    db = status_context["db"]
    coordinator = status_context["coordinator"]
    request_id = status_context["request_id"]

    shelter = Shelter(
        name="Capacity Security Test Shelter",
        address="Test Address",
        manager_id=coordinator.id,
        total_capacity=20,
        current_occupancy=18,
        facilities=["FOOD", "WATER"],
        status="ACTIVE",
    )

    db.add(shelter)
    db.flush()

    request = db.get(ReliefRequest, request_id)

    assert request.people_count == 5

    request.status = "APPROVED"

    proposed_plan = {
        "shelter_id": shelter.id,
        "volunteer_id": None,
        "allocation_details": {
            "food_note": "Test description only (20); no inventory reserved",
        },
    }

    db.add(
        ApprovalRequest(
            workflow_id=f"capacity-test-{uuid4().hex}",
            request_id=request_id,
            approval_type="ALLOCATION",
            proposed_plan=proposed_plan,
            decision="APPROVED",
            approved_by=coordinator.id,
            decided_at=datetime.now(timezone.utc),
        )
    )

    db.flush()

    with TestClient(app) as client:
        response = client.post(
            "/allocations/",
            json={
                "request_id": request_id,
                **proposed_plan,
            },
        )

    assert response.status_code == 409, response.text

    db.expire_all()

    saved_shelter = db.get(Shelter, shelter.id)

    assert saved_shelter.current_occupancy == 18

    assert (
        db.query(Allocation)
        .filter(Allocation.request_id == request_id)
        .count()
        == 0
    )


def test_successful_allocation_reserves_shelter_capacity(
    status_context,
):
    from app.models.models import Shelter

    db = status_context["db"]
    coordinator = status_context["coordinator"]
    request_id = status_context["request_id"]

    shelter = Shelter(
        name="Reservation Test Shelter",
        address="Test Address",
        manager_id=coordinator.id,
        total_capacity=20,
        current_occupancy=10,
        facilities=["FOOD", "WATER"],
        status="ACTIVE",
    )

    db.add(shelter)
    db.flush()

    request = db.get(ReliefRequest, request_id)

    assert request.people_count == 5

    request.status = "APPROVED"

    proposed_plan = {
        "shelter_id": shelter.id,
        "volunteer_id": None,
        "allocation_details": {
            "food_note": "Test description only (20); no inventory reserved",
        },
    }

    db.add(
        ApprovalRequest(
            workflow_id=f"reservation-{uuid4().hex}",
            request_id=request_id,
            approval_type="ALLOCATION",
            proposed_plan=proposed_plan,
            decision="APPROVED",
            approved_by=coordinator.id,
            decided_at=datetime.now(timezone.utc),
        )
    )

    db.flush()

    with TestClient(app) as client:
        response = client.post(
            "/allocations/",
            json={
                "request_id": request_id,
                **proposed_plan,
            },
        )

    assert response.status_code == 201, response.text

    db.expire_all()

    saved_shelter = db.get(Shelter, shelter.id)

    # 10 occupied + 5 newly reserved spaces
    assert saved_shelter.current_occupancy == 15

    assert (
        db.query(Allocation)
        .filter(Allocation.request_id == request_id)
        .count()
        == 1
    )

    assert db.get(ReliefRequest, request_id).status == "ALLOCATED"


def test_cancelling_allocation_releases_shelter_capacity(
    status_context,
):
    from app.models.models import Shelter

    db = status_context["db"]
    coordinator = status_context["coordinator"]
    request_id = status_context["request_id"]

    shelter = Shelter(
        name="Cancellation Test Shelter",
        address="Test Address",
        manager_id=coordinator.id,
        total_capacity=20,
        current_occupancy=10,
        facilities=["FOOD", "WATER"],
        status="ACTIVE",
    )

    db.add(shelter)
    db.flush()

    request = db.get(ReliefRequest, request_id)

    assert request.people_count == 5
    request.status = "APPROVED"

    proposed_plan = {
        "shelter_id": shelter.id,
        "volunteer_id": None,
        "allocation_details": {
            "food_note": "Test description only (20); no inventory reserved",
        },
    }

    db.add(
        ApprovalRequest(
            workflow_id=f"cancellation-{uuid4().hex}",
            request_id=request_id,
            approval_type="ALLOCATION",
            proposed_plan=proposed_plan,
            decision="APPROVED",
            approved_by=coordinator.id,
            decided_at=datetime.now(timezone.utc),
        )
    )

    db.flush()

    with TestClient(app) as client:
        created = client.post(
            "/allocations/",
            json={
                "request_id": request_id,
                **proposed_plan,
            },
        )

        assert created.status_code == 201, created.text
        allocation_id = created.json()["id"]

        db.expire_all()

        assert db.get(Shelter, shelter.id).current_occupancy == 15

        cancelled = client.patch(
            f"/allocations/{allocation_id}/status",
            json={"status": "CANCELLED"},
        )

        assert cancelled.status_code == 200, cancelled.text
        assert cancelled.json()["status"] == "CANCELLED"

        db.expire_all()

        # Five previously reserved spaces must be released.
        assert db.get(Shelter, shelter.id).current_occupancy == 10

        # Cancelling twice must never release spaces twice.
        repeated = client.patch(
            f"/allocations/{allocation_id}/status",
            json={"status": "CANCELLED"},
        )

        assert repeated.status_code == 409, repeated.text

    db.expire_all()

    saved = db.get(Allocation, allocation_id)
    saved_shelter = db.get(Shelter, shelter.id)

    assert saved.status == "CANCELLED"
    assert saved_shelter.current_occupancy == 10

    from app.models.models import AuditLog

    db.expire_all()

    cancellation_logs = (
        db.query(AuditLog)
        .filter(
            AuditLog.action == "ALLOCATION_CANCELLED",
            AuditLog.entity_type == "Allocation",
            AuditLog.entity_id == allocation_id,
        )
        .all()
    )

    assert len(cancellation_logs) == 1
    assert cancellation_logs[0].user_id == coordinator.id
    assert "cancelled" in cancellation_logs[0].description.lower()

def test_duplicate_pending_allocation_approval_rejected(
    status_context,
):
    db = status_context["db"]
    request_id = status_context["request_id"]

    plan = {
        "shelter_id": None,
        "volunteer_id": None,
        "allocation_details": {
            "food_note": "Test description only (20); no inventory reserved",
        },
    }

    with TestClient(app) as client:
        first = client.post(
            "/approvals/",
            json={
                "workflow_id": f"first-{uuid4().hex}",
                "request_id": request_id,
                "approval_type": "ALLOCATION",
                "proposed_plan": plan,
            },
        )

        assert first.status_code == 201, first.text

        second = client.post(
            "/approvals/",
            json={
                "workflow_id": f"second-{uuid4().hex}",
                "request_id": request_id,
                "approval_type": "ALLOCATION",
                "proposed_plan": {
                    **plan,
                    "allocation_details": {
                        "food_note": "Test description only (50); no inventory reserved",
                    },
                },
            },
        )

    assert second.status_code == 409, second.text

    db.expire_all()

    approvals = (
        db.query(ApprovalRequest)
        .filter(
            ApprovalRequest.request_id == request_id,
            ApprovalRequest.approval_type == "ALLOCATION",
        )
        .all()
    )

    assert len(approvals) == 1
    assert approvals[0].decision == "PENDING"


def test_inventory_reservation_and_cancellation(status_context):
    from app.models.models import (
        Allocation,
        ApprovalRequest,
        AuditLog,
        Inventory,
        Organization,
        Resource,
    )

    db = status_context["db"]
    request_id = status_context["request_id"]
    coordinator = status_context["coordinator"]

    suffix = uuid4().hex[:12]

    organization = Organization(
        name=f"Inventory Integration Organization {suffix}",
        address="Test Address",
        contact_email=f"inventory-{suffix}@example.com",
        contact_phone="9000099933",
        verification_status="VERIFIED",
    )

    resource = Resource(
        resource_name="Integration Test Food Kits",
        category="FOOD",
        unit="kits",
    )

    db.add_all([organization, resource])
    db.flush()

    inventory = Inventory(
        organization_id=organization.id,
        resource_id=resource.id,
        available_quantity=15,
        reserved_quantity=0,
    )

    db.add(inventory)
    db.flush()

    inventory_id = inventory.id

    plan = {
        "shelter_id": None,
        "volunteer_id": None,
        "allocation_details": {
            "inventory_reservations": [
                {
                    "inventory_id": inventory_id,
                    "quantity": 20,
                }
            ]
        },
    }

    relief_request = db.get(ReliefRequest, request_id)
    relief_request.status = "APPROVED"

    approval = ApprovalRequest(
        workflow_id=f"inventory-test-{suffix}",
        request_id=request_id,
        approval_type="ALLOCATION",
        proposed_plan=plan,
        decision="APPROVED",
        approved_by=coordinator.id,
        decided_at=datetime.now(timezone.utc),
    )

    db.add(approval)
    db.flush()

    with TestClient(app) as client:

        # Insufficient stock must block allocation.
        insufficient = client.post(
            "/allocations/",
            json={
                "request_id": request_id,
                **plan,
            },
        )

        assert insufficient.status_code == 409, insufficient.text

        db.expire_all()
        saved_inventory = db.get(Inventory, inventory_id)

        assert saved_inventory.available_quantity == 15
        assert saved_inventory.reserved_quantity == 0

        assert (
            db.query(Allocation)
            .filter(Allocation.request_id == request_id)
            .count()
            == 0
        )

        # Increase stock, then create the approved allocation.
        saved_inventory.available_quantity = 30
        saved_inventory.physical_quantity = 30
        db.flush()

        created = client.post(
            "/allocations/",
            json={
                "request_id": request_id,
                **plan,
            },
        )

        assert created.status_code == 201, created.text
        allocation_id = created.json()["id"]

        db.expire_all()
        saved_inventory = db.get(Inventory, inventory_id)

        assert saved_inventory.available_quantity == 10
        assert saved_inventory.reserved_quantity == 20

        # Cancellation must restore inventory exactly once.
        cancelled = client.patch(
            f"/allocations/{allocation_id}/status",
            json={"status": "CANCELLED"},
        )

        assert cancelled.status_code == 200, cancelled.text

        db.expire_all()
        saved_inventory = db.get(Inventory, inventory_id)

        assert saved_inventory.available_quantity == 30
        assert saved_inventory.reserved_quantity == 0

        repeated = client.patch(
            f"/allocations/{allocation_id}/status",
            json={"status": "CANCELLED"},
        )

        assert repeated.status_code == 409, repeated.text

    db.expire_all()

    assert db.get(Inventory, inventory_id).available_quantity == 30
    assert db.get(Inventory, inventory_id).reserved_quantity == 0

    creation_logs = db.query(AuditLog).filter(
        AuditLog.action == "ALLOCATION_CREATED",
        AuditLog.entity_type == "Allocation",
        AuditLog.entity_id == allocation_id,
    ).all()

    cancellation_logs = db.query(AuditLog).filter(
        AuditLog.action == "ALLOCATION_CANCELLED",
        AuditLog.entity_type == "Allocation",
        AuditLog.entity_id == allocation_id,
    ).all()

    assert len(creation_logs) == 1
    assert len(cancellation_logs) == 1
    assert creation_logs[0].user_id == coordinator.id
    assert cancellation_logs[0].user_id == coordinator.id

