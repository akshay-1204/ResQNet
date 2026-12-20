from datetime import datetime, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.core.dependencies import get_current_user
from app.main import app
from app.models.models import ReliefRequest, Shelter
from conftest import make_supervisor_result, session_bearer_headers
from test_relief_status_protection import status_context


@pytest.mark.parametrize("assistance_type", [["SHELTER"], "SHELTER"])
def test_citizen_to_supervisor_approval_and_tracking(status_context, monkeypatch, assistance_type):
    """Use real JWTs, deterministic agents, database, APIs, and rollback-only data."""
    ctx = status_context
    db = ctx["db"]
    disaster_id = db.get(ReliefRequest, ctx["request_id"]).disaster_id
    shelter = Shelter(name="MVP integration shelter", address="Test location",
                      manager_id=ctx["coordinator"].id, total_capacity=100,
                      current_occupancy=0, status="ACTIVE", operationally_suitable=True,
                      latitude=17.38, longitude=78.48)
    db.add(shelter)
    db.flush()
    suffix = uuid4().hex[:10]
    monkeypatch.setattr("app.api.routes.users.send_welcome_email", lambda *args: True)
    from app.schemas.intake import IntakeResult
    monkeypatch.setattr(
        "app.api.routes.supervisor.analyze_emergency_request",
        lambda *args, **kwargs: IntakeResult(
            location="Test location", people_count=3,
            assistance_required=["SHELTER"], priority="MEDIUM",
        ),
    )
    monkeypatch.setattr(
        "app.api.routes.supervisor.analyze_supervisor_request",
        lambda **kwargs: make_supervisor_result(
            kwargs["request_id"], people_count=3, shelter_id=shelter.id,
        ),
    )
    original_override = app.dependency_overrides.pop(get_current_user, None)
    try:
        with TestClient(app) as client:
            registered = client.post("/users/", json={
                "full_name": "MVP Test Citizen", "email": f"mvp-{suffix}@example.com",
                "phone": f"7{int(suffix[:8], 16) % 1000000000:09d}", "password": "test-password-123",
            })
            assert registered.status_code == 201, registered.text
            login = client.post("/users/login", json={"email": f"mvp-{suffix}@example.com", "password": "test-password-123"})
            assert login.status_code == 200, login.text
            citizen_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
            profile = client.post("/citizens/", headers=citizen_headers, json={"location": "Test location"})
            assert profile.status_code == 201, profile.text
            request = client.post("/relief-requests/", headers={**citizen_headers, "Idempotency-Key": f"mvp-shelter-{suffix}"}, json={
                "disaster_id": disaster_id, "description": "Test group needs shelter",
                "location": "Test location", "people_count": 3, "assistance_type": assistance_type,
                "latitude": 17.38, "longitude": 78.48,
                "location_accuracy_m": 10, "location_source": "BROWSER_GPS",
                "location_confirmed": True, "location_captured_at": datetime.now(timezone.utc).isoformat(),
                "state": "Test State", "district": "Test District", "city": "Test City",
            })
            assert request.status_code == 201, request.text
            request_id = request.json()["id"]
            assert client.post("/ai/supervisor/proposals", headers=citizen_headers, json={"request_id": request_id}).status_code == 403
            admin = ctx["coordinator"]
            staff_headers = session_bearer_headers(db, admin)
            proposal_response = client.post("/ai/supervisor/proposals", headers=staff_headers, json={"request_id": request_id})
            assert proposal_response.status_code == 201, proposal_response.text
            proposal = proposal_response.json()
            assert proposal["decision"] == "PENDING"
            assert client.patch(f"/approvals/{proposal['id']}/decision", headers=citizen_headers, json={"decision": "APPROVED"}).status_code == 403
            decision = client.patch(f"/approvals/{proposal['id']}/decision", headers=staff_headers, json={"decision": "APPROVED"})
            assert decision.status_code == 200, decision.text
            plan = proposal["proposed_plan"]
            chosen_shelter = db.get(Shelter, plan["shelter_id"]) if plan["shelter_id"] else None
            original_occupancy = chosen_shelter.current_occupancy if chosen_shelter else None
            allocated = client.post("/allocations/", headers=staff_headers, json={"request_id": request_id, **plan})
            assert allocated.status_code == 200, allocated.text
            if chosen_shelter:
                db.refresh(chosen_shelter)
                assert chosen_shelter.current_occupancy == original_occupancy
                assert chosen_shelter.reserved_occupancy == 3
            allocation_id = allocated.json()["id"]
            dispatched = client.post(f"/allocations/{allocation_id}/dispatch", headers=staff_headers)
            assert dispatched.status_code == 200, dispatched.text
            if chosen_shelter:
                db.refresh(chosen_shelter)
                assert chosen_shelter.current_occupancy == original_occupancy + 3
                assert chosen_shelter.reserved_occupancy == 0
            tracking = client.get("/relief-requests/my-requests", headers=citizen_headers)
            assert tracking.status_code == 200
            assert next(item for item in tracking.json() if item["id"] == request_id)["status"] == "DISPATCHED"
    finally:
        if original_override is not None:
            app.dependency_overrides[get_current_user] = original_override
