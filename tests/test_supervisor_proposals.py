from datetime import datetime, timedelta, timezone

import pytest

from app.models.models import AgentRun, ApprovalRequest, Shelter, User, Vehicle, Volunteer
from app.schemas.intake import IntakeResult
from conftest import make_supervisor_result
from test_supervisor_integration import supervisor_context, supervisor_http_client


def mock_intake_provider(monkeypatch):
    """Keep proposal tests independent of the external NVIDIA service."""
    monkeypatch.setattr(
        "app.api.routes.supervisor.analyze_emergency_request",
        lambda *args, **kwargs: IntakeResult(
            location="Synthetic test location",
            people_count=5,
            assistance_required=["SHELTER"],
            priority="MEDIUM",
        ),
    )


def make_eligible_test_volunteer(context, suffix, *, skill="SHELTER"):
    """Complete the isolated manual review through the supported test API."""
    db = context["db"]
    suffix = str(suffix)
    user = User(
        full_name="Proposal Test Volunteer",
        email=f"proposal-volunteer-{suffix}@example.com",
        phone=f"6{int(suffix[:8], 16) % 1000000000:09d}",
        hashed_password="test-only-not-for-login",
        role="VOLUNTEER",
        is_active=True,
    )
    db.add(user)
    db.flush()

    with supervisor_http_client(db, user) as client:
        created = client.post(
            "/volunteers/",
            json={
                # Matching requires an explicitly declared relevant skill.
                "skills": [skill],
                "training_details": "Synthetic test-only training profile",
                "operational_areas": ["Test District"],
            },
        )
        assert created.status_code == 201, created.text
        volunteer_id = created.json()["id"]
        identity = client.post(
            "/identity/verifications",
            json={
                "identity_type": "ALTERNATIVE",
                "method": "MANUAL",
                "purpose": "Synthetic isolated responder review test",
                "consent": True,
            },
        )
        assert identity.status_code == 201, identity.text

    admin = context["administrator"]
    with supervisor_http_client(db, admin) as client:
        identity_id = identity.json()["id"]
        under_review = client.patch(
            f"/identity/admin/verifications/{identity_id}",
            json={"status": "UNDER_REVIEW", "remarks": "Synthetic review initiated"},
        )
        assert under_review.status_code == 200, under_review.text
        approved_identity = client.patch(
            f"/identity/admin/verifications/{identity_id}",
            json={
                "status": "VERIFIED",
                "remarks": "Synthetic evidence review in isolated test",
                "manual_evidence_reviewed": True,
                "manual_evidence_type": "ALTERNATIVE_GOVERNMENT_ID_IN_PERSON",
            },
        )
        assert approved_identity.status_code == 200, approved_identity.text
        phone = client.post(
            "/identity/admin/manual-phone-verifications",
            json={
                "public_reference_id": created.json()["public_reference_id"],
                "target": "RESPONDER_PHONE",
                "evidence_type": "IN_PERSON_DEVICE_CONTROL",
                "evidence_confirmed": True,
            },
        )
        assert phone.status_code == 200, phone.text
        under_review = client.patch(
            f"/volunteers/{volunteer_id}/verification",
            json={"verification_status": "UNDER_REVIEW", "remarks": "Synthetic review started"},
        )
        assert under_review.status_code == 200, under_review.text
        approval = client.patch(
            f"/volunteers/{volunteer_id}/verification",
            json={"verification_status": "VERIFIED", "remarks": "Synthetic test review completed"},
        )
        assert approval.status_code == 200, approval.text

    with supervisor_http_client(db, user) as client:
        available = client.patch(
            "/volunteers/me/availability",
            json={"availability_status": "AVAILABLE"},
        )
        assert available.status_code == 200, available.text
        declaration = client.post(
            "/volunteers/me/disaster-availability",
            json={
                "disaster_id": context["disaster_id"],
                "operational_area": {
                    "state": "Test State",
                    "district": "Test District",
                    "city": "Test City",
                },
                "available_from": (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(),
                "available_until": (datetime.now(timezone.utc) + timedelta(hours=4)).isoformat(),
                "skills": [skill],
                "capacity": 1,
            },
        )
        assert declaration.status_code == 201, declaration.text
    return user, db.get(Volunteer, volunteer_id)


def test_supervisor_proposal_approval_and_allocation(supervisor_context, monkeypatch):
    """Exercise the real API and database with a controlled AI recommendation."""
    mock_intake_provider(monkeypatch)
    context = supervisor_context
    db = context["db"]
    # This scenario includes a vehicle, so use a transport request category.
    # V2 matching correctly excludes vehicles for shelter-only requests.
    from app.models.models import DisasterEvent, ReliefRequest
    request = db.get(ReliefRequest, context["request_id"])
    disaster = db.get(DisasterEvent, context["disaster_id"])
    request.assistance_type = ["EVACUATION"]
    disaster.supported_relief_categories = [
        *disaster.supported_relief_categories, "EVACUATION",
    ]
    db.flush()
    shelter = Shelter(
        name="Proposal test shelter", address="Test address",
        manager_id=context["coordinator"].id, total_capacity=20,
        current_occupancy=0, status="ACTIVE",
        operational_status="OPERATIONAL", operationally_suitable=True,
        latitude=17.385, longitude=78.4867,
    )
    db.add(shelter)
    db.flush()
    volunteer_user, volunteer = make_eligible_test_volunteer(
        context, shelter.id, skill="EVACUATION",
    )
    vehicle = Vehicle(
        vehicle_type="Van", seating_capacity=6,
        availability_status="AVAILABLE", operational_status="OPERATIONAL",
        verification_status="VERIFIED", volunteer_id=volunteer.id,
        latitude=17.385, longitude=78.4867,
    )
    db.add(vehicle)
    db.flush()
    monkeypatch.setattr(
        "app.api.routes.supervisor.analyze_supervisor_request",
        lambda **kwargs: make_supervisor_result(
            context["request_id"], people_count=5, shelter_id=shelter.id,
            volunteer_id=volunteer.id, vehicle_id=vehicle.id,
        ),
    )

    with supervisor_http_client(db, context["administrator"]) as client:
        created = client.post("/ai/supervisor/proposals", json={"request_id": context["request_id"], "vehicle_id": vehicle.id})
        assert created.status_code == 201, created.text
        proposal = created.json()
        assert proposal["decision"] == "PENDING"
        assert proposal["proposed_plan"]["shelter_id"] == shelter.id
        assert proposal["proposed_plan"]["allocation_details"]["vehicle_id"] == vehicle.id
        assert client.get(f"/approvals/{proposal['id']}/workflow").json()["status"] == "AWAITING_APPROVAL"
        assert db.query(AgentRun).filter_by(workflow_id=proposal["workflow_id"]).count() == 1

        duplicate = client.post("/ai/supervisor/proposals", json={"request_id": context["request_id"]})
        assert duplicate.status_code == 409
        assert db.query(ApprovalRequest).filter_by(request_id=context["request_id"]).count() == 1
        assert db.query(AgentRun).filter_by(agent_name="SUPERVISOR", request_id=context["request_id"]).count() == 1

        plan = proposal["proposed_plan"]
        allocation_payload = {"request_id": context["request_id"], **plan}
        assert client.post("/allocations/", json=allocation_payload).status_code == 409

        with supervisor_http_client(db, context["administrator"]) as admin_client:
            decision = admin_client.patch(
                f"/approvals/{proposal['id']}/decision",
                json={"decision": "APPROVED", "remarks": "Reviewed"},
            )
        assert decision.status_code == 200, decision.text
        assert client.get(f"/approvals/{proposal['id']}/workflow").json()["status"] == "APPROVED"
        # Repeating the same approved decision is idempotent once its
        # transactionally linked allocation exists.
        repeated_decision = client.patch(
            f"/approvals/{proposal['id']}/decision",
            json={"decision": "APPROVED"},
        )
        assert repeated_decision.status_code == 200, repeated_decision.text
        from app.models.models import Allocation
        assert db.query(Allocation).filter_by(approval_request_id=proposal["id"]).count() == 1
        allocation = client.post("/allocations/", json=allocation_payload)
        assert allocation.status_code == 200, allocation.text
        assert allocation.json()["id"]
        db.refresh(shelter)
        assert shelter.current_occupancy == 0
        assert shelter.reserved_occupancy == 5
        db.refresh(volunteer)
        # Approval creates the assignment but does not dispatch it. Volunteer
        # status changes to ON_DUTY only at the separate dispatch step.
        assert volunteer.availability_status == "AVAILABLE"
        db.refresh(vehicle)
        # Allocation reserves and locks the vehicle; dispatch is the operation
        # that changes it to IN_USE.
        assert vehicle.availability_status == "AVAILABLE"
        with supervisor_http_client(db, volunteer_user) as volunteer_client:
            blocked = volunteer_client.patch(
                "/volunteers/me/availability", json={"availability_status": "AVAILABLE"}
            )
            assert blocked.status_code == 409
        repeated = client.post("/allocations/", json=allocation_payload)
        assert repeated.status_code == 200, repeated.text
        cancelled = client.patch(f"/allocations/{allocation.json()['id']}/status", json={"status": "CANCELLED"})
        assert cancelled.status_code == 200, cancelled.text
        db.refresh(shelter)
        assert shelter.reserved_occupancy == 0
        db.refresh(volunteer)
        assert volunteer.availability_status == "AVAILABLE"
        db.refresh(vehicle)
        assert vehicle.availability_status == "AVAILABLE"


def test_supervisor_proposal_forbidden_to_citizen(supervisor_context):
    with supervisor_http_client(supervisor_context["db"], supervisor_context["citizen"]) as client:
        response = client.post(
            "/ai/supervisor/proposals", json={"request_id": supervisor_context["request_id"]}
        )
    assert response.status_code == 403


def test_rejection_resumes_and_blocks_allocation(supervisor_context, monkeypatch):
    mock_intake_provider(monkeypatch)
    ctx = supervisor_context
    db = ctx["db"]
    shelter = Shelter(name="Rejection test", address="Test", manager_id=ctx["coordinator"].id,
                      total_capacity=20, current_occupancy=0, status="ACTIVE",
                      operational_status="OPERATIONAL", operationally_suitable=True,
                      latitude=17.385, longitude=78.4867)
    db.add(shelter)
    db.flush()
    monkeypatch.setattr(
        "app.api.routes.supervisor.analyze_supervisor_request",
        lambda **kwargs: make_supervisor_result(
            ctx["request_id"], people_count=5, shelter_id=shelter.id,
        ),
    )
    with supervisor_http_client(db, ctx["coordinator"]) as client:
        created = client.post("/ai/supervisor/proposals", json={"request_id": ctx["request_id"]})
        assert created.status_code == 201, created.text
        proposal = created.json()
    with supervisor_http_client(db, ctx["administrator"]) as admin_client:
        decision = admin_client.patch(f"/approvals/{proposal['id']}/decision", json={"decision": "REJECTED", "remarks": "Synthetic rejection reason"})
        assert decision.status_code == 200, decision.text
        assert admin_client.get(f"/approvals/{proposal['id']}/workflow").json()["status"] == "REJECTED"
        duplicate = admin_client.patch(
            f"/approvals/{proposal['id']}/decision",
            json={"decision": "REJECTED", "remarks": "Synthetic duplicate decision"},
        )
        # Same-reviewer retries of the same decision are idempotent; a
        # conflicting decision remains rejected by the endpoint.
        assert duplicate.status_code == 200, duplicate.text
        assert duplicate.json()["decision"] == "REJECTED"
    with supervisor_http_client(db, ctx["coordinator"]) as client:
        allocation = client.post("/allocations/", json={"request_id": ctx["request_id"], **proposal["proposed_plan"]})
        assert allocation.status_code == 409
        from app.models.models import Allocation
        assert db.query(Allocation).filter_by(request_id=ctx["request_id"]).count() == 0


def test_modified_plan_rolls_back_decision(supervisor_context, monkeypatch):
    mock_intake_provider(monkeypatch)
    ctx = supervisor_context
    db = ctx["db"]
    shelter = Shelter(name="Tamper test", address="Test", manager_id=ctx["coordinator"].id,
                      total_capacity=20, current_occupancy=0, status="ACTIVE",
                      operational_status="OPERATIONAL", operationally_suitable=True,
                      latitude=17.385, longitude=78.4867)
    db.add(shelter)
    db.flush()
    monkeypatch.setattr(
        "app.api.routes.supervisor.analyze_supervisor_request",
        lambda **kwargs: make_supervisor_result(
            ctx["request_id"], people_count=5, shelter_id=shelter.id,
        ),
    )
    with supervisor_http_client(db, ctx["administrator"]) as client:
        proposal = client.post("/ai/supervisor/proposals", json={"request_id": ctx["request_id"]}).json()
        row = db.get(ApprovalRequest, proposal["id"])
        row.proposed_plan = {**row.proposed_plan, "shelter_id": None}
        db.flush()
        response = client.patch(f"/approvals/{proposal['id']}/decision", json={"decision": "APPROVED"})
        assert response.status_code == 409
        db.expire_all()
        assert db.get(ApprovalRequest, proposal["id"]).decision == "PENDING"


def test_checkpoint_failure_rolls_back_proposal(supervisor_context, monkeypatch):
    mock_intake_provider(monkeypatch)
    ctx = supervisor_context
    db = ctx["db"]
    shelter = Shelter(name="Checkpoint failure", address="Test", manager_id=ctx["coordinator"].id,
                      total_capacity=20, current_occupancy=0, status="ACTIVE",
                      operational_status="OPERATIONAL", operationally_suitable=True,
                      latitude=17.385, longitude=78.4867)
    db.add(shelter)
    db.flush()
    monkeypatch.setattr(
        "app.api.routes.supervisor.analyze_supervisor_request",
        lambda **kwargs: make_supervisor_result(
            ctx["request_id"], people_count=5, shelter_id=shelter.id,
        ),
    )

    def fail_checkpoint(*args):
        raise RuntimeError("simulated checkpoint failure")

    monkeypatch.setattr("app.api.routes.approvals.start_approval_checkpoint", fail_checkpoint)
    with supervisor_http_client(db, ctx["coordinator"]) as client:
        failed = client.post(
            "/ai/supervisor/proposals",
            json={"request_id": ctx["request_id"]},
        )
        assert failed.status_code == 503, failed.text
    assert db.query(ApprovalRequest).filter_by(request_id=ctx["request_id"]).count() == 0
    failed_run = db.query(AgentRun).filter_by(
        request_id=ctx["request_id"], agent_name="SUPERVISOR",
    ).one()
    assert failed_run.execution_status == "FAILED"
