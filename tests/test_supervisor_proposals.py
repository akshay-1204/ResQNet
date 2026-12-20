from types import SimpleNamespace

import pytest

from app.models.models import AgentRun, ApprovalRequest, Shelter, User, Vehicle, Volunteer
from app.schemas.intake import IntakeResult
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


def test_supervisor_proposal_approval_and_allocation(supervisor_context, monkeypatch):
    """Exercise the real API and database with a controlled AI recommendation."""
    mock_intake_provider(monkeypatch)
    context = supervisor_context
    db = context["db"]
    shelter = Shelter(
        name="Proposal test shelter", address="Test address",
        manager_id=context["coordinator"].id, total_capacity=20,
        current_occupancy=0, status="ACTIVE",
    )
    db.add(shelter)
    db.flush()
    volunteer_user = User(
        full_name="Proposal Volunteer", email=f"proposal-{shelter.id}@example.com",
        phone=f"6{shelter.id:09d}", hashed_password="test-only",
        role="VOLUNTEER", is_active=True,
    )
    db.add(volunteer_user)
    db.flush()
    volunteer = Volunteer(user_id=volunteer_user.id, availability_status="AVAILABLE", verification_status="VERIFIED")
    db.add(volunteer)
    vehicle = Vehicle(vehicle_type="Van", seating_capacity=6, availability_status="AVAILABLE")
    db.add(vehicle)
    db.flush()
    recommendation = SimpleNamespace(
        allocation=SimpleNamespace(
            shelter=SimpleNamespace(shelter_id=shelter.id),
            volunteer=SimpleNamespace(volunteer_id=volunteer.id), resources=[], recommendation_summary="Human review required",
        ),
        model_dump=lambda **kwargs: {"summary": "Controlled test recommendation"},
    )
    monkeypatch.setattr(
        "app.api.routes.supervisor.analyze_supervisor_request",
        lambda **kwargs: recommendation,
    )

    with supervisor_http_client(db, context["coordinator"]) as client:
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

        decision = client.patch(
            f"/approvals/{proposal['id']}/decision",
            json={"decision": "APPROVED", "remarks": "Reviewed"},
        )
        assert decision.status_code == 200, decision.text
        assert client.get(f"/approvals/{proposal['id']}/workflow").json()["status"] == "APPROVED"
        assert client.patch(f"/approvals/{proposal['id']}/decision", json={"decision": "APPROVED"}).status_code == 409
        volunteer.availability_status = "UNAVAILABLE"
        db.flush()
        assert client.post("/allocations/", json=allocation_payload).status_code == 409
        db.refresh(shelter)
        assert shelter.current_occupancy == 0
        volunteer.availability_status = "AVAILABLE"
        db.flush()
        allocation = client.post("/allocations/", json=allocation_payload)
        assert allocation.status_code == 201, allocation.text
        db.refresh(shelter)
        assert shelter.current_occupancy == 5
        db.refresh(volunteer)
        assert volunteer.availability_status == "ON_DUTY"
        db.refresh(vehicle)
        assert vehicle.availability_status == "IN_USE"
        with supervisor_http_client(db, volunteer_user) as volunteer_client:
            blocked = volunteer_client.patch(
                "/volunteers/me/availability", json={"availability_status": "AVAILABLE"}
            )
            assert blocked.status_code == 409
        assert client.post("/allocations/", json=allocation_payload).status_code == 409
        cancelled = client.patch(f"/allocations/{allocation.json()['id']}/status", json={"status": "CANCELLED"})
        assert cancelled.status_code == 200, cancelled.text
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
                      total_capacity=20, current_occupancy=0, status="ACTIVE")
    db.add(shelter)
    db.flush()
    recommendation = SimpleNamespace(
        allocation=SimpleNamespace(shelter=SimpleNamespace(shelter_id=shelter.id),
                                   volunteer=None, resources=[], recommendation_summary="Review"),
        model_dump=lambda **kwargs: {"summary": "Controlled recommendation"},
    )
    monkeypatch.setattr("app.api.routes.supervisor.analyze_supervisor_request", lambda **kwargs: recommendation)
    with supervisor_http_client(db, ctx["coordinator"]) as client:
        created = client.post("/ai/supervisor/proposals", json={"request_id": ctx["request_id"]})
        assert created.status_code == 201, created.text
        proposal = created.json()
        decision = client.patch(f"/approvals/{proposal['id']}/decision", json={"decision": "REJECTED"})
        assert decision.status_code == 200, decision.text
        assert client.get(f"/approvals/{proposal['id']}/workflow").json()["status"] == "REJECTED"
        assert client.patch(f"/approvals/{proposal['id']}/decision", json={"decision": "REJECTED"}).status_code == 409
        allocation = client.post("/allocations/", json={"request_id": ctx["request_id"], **proposal["proposed_plan"]})
        assert allocation.status_code == 409


def test_modified_plan_rolls_back_decision(supervisor_context, monkeypatch):
    mock_intake_provider(monkeypatch)
    ctx = supervisor_context
    db = ctx["db"]
    shelter = Shelter(name="Tamper test", address="Test", manager_id=ctx["coordinator"].id,
                      total_capacity=20, current_occupancy=0, status="ACTIVE")
    db.add(shelter)
    db.flush()
    recommendation = SimpleNamespace(
        allocation=SimpleNamespace(shelter=SimpleNamespace(shelter_id=shelter.id),
                                   volunteer=None, resources=[], recommendation_summary="Review"),
        model_dump=lambda **kwargs: {"summary": "Controlled recommendation"},
    )
    monkeypatch.setattr("app.api.routes.supervisor.analyze_supervisor_request", lambda **kwargs: recommendation)
    with supervisor_http_client(db, ctx["coordinator"]) as client:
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
                      total_capacity=20, current_occupancy=0, status="ACTIVE")
    db.add(shelter)
    db.flush()
    recommendation = SimpleNamespace(
        allocation=SimpleNamespace(shelter=SimpleNamespace(shelter_id=shelter.id),
                                   volunteer=None, resources=[], recommendation_summary="Review"),
        model_dump=lambda **kwargs: {"summary": "Controlled recommendation"},
    )
    monkeypatch.setattr("app.api.routes.supervisor.analyze_supervisor_request", lambda **kwargs: recommendation)

    def fail_checkpoint(*args):
        raise RuntimeError("simulated checkpoint failure")

    monkeypatch.setattr("app.api.routes.approvals.start_approval_checkpoint", fail_checkpoint)
    with supervisor_http_client(db, ctx["coordinator"]) as client:
        with pytest.raises(RuntimeError, match="simulated checkpoint failure"):
            client.post("/ai/supervisor/proposals", json={"request_id": ctx["request_id"]})
    assert db.query(ApprovalRequest).filter_by(request_id=ctx["request_id"]).count() == 0
    assert db.query(AgentRun).filter_by(request_id=ctx["request_id"], agent_name="SUPERVISOR").count() == 0
