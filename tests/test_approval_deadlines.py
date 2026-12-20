from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app.models.models import AgentRun, Notification, Shelter, User
from test_supervisor_integration import supervisor_context, supervisor_http_client


def controlled_proposal(ctx, monkeypatch):
    db = ctx["db"]
    shelter = Shelter(name="Deadline test", address="Test", manager_id=ctx["coordinator"].id,
                      total_capacity=20, current_occupancy=0, status="ACTIVE")
    db.add(shelter)
    db.flush()
    recommendation = SimpleNamespace(
        allocation=SimpleNamespace(shelter=SimpleNamespace(shelter_id=shelter.id), volunteer=None,
                                   resources=[], recommendation_summary="Review"),
        model_dump=lambda **kwargs: {"summary": "Controlled recommendation"},
    )
    monkeypatch.setattr(
        "app.api.routes.supervisor.analyze_supervisor_request",
        lambda **kwargs: recommendation,
    )
    monkeypatch.setattr("app.api.routes.supervisor.analyze_supervisor_request", lambda **kwargs: recommendation)


def test_assigned_reviewer_enforced(supervisor_context, monkeypatch):
    ctx = supervisor_context
    db = ctx["db"]
    controlled_proposal(ctx, monkeypatch)
    reviewer = User(full_name="Assigned reviewer", email=f"review-{ctx['request_id']}@example.com",
                    phone=f"5{ctx['request_id']:09d}", hashed_password="test-only",
                    role="ADMIN", is_active=True)
    db.add(reviewer)
    db.flush()
    with supervisor_http_client(db, ctx["coordinator"]) as client:
        created = client.post("/ai/supervisor/proposals", json={"request_id": ctx["request_id"], "reviewer_id": reviewer.id})
        assert created.status_code == 201, created.text
        proposal = created.json()
        state = client.get(f"/approvals/{proposal['id']}/workflow").json()
        assert state["reviewer_id"] == reviewer.id
        assert state["expires_at"]
        queued = db.query(Notification).filter_by(event_key=f"approval_requested:{proposal['id']}:user:{reviewer.id}").one()
        assert queued.email_status == "PENDING"
        assert client.patch(f"/approvals/{proposal['id']}/decision", json={"decision": "APPROVED"}).status_code == 403
        assert client.post(f"/approvals/{proposal['id']}/expire").status_code == 409
    with supervisor_http_client(db, reviewer) as client:
        assert client.patch(f"/approvals/{proposal['id']}/decision", json={"decision": "APPROVED"}).status_code == 200
        decision_notice = db.query(Notification).filter_by(
            event_key=f"approval_decided:{proposal['id']}:user:{ctx['coordinator'].id}"
        ).one()
        assert decision_notice.email_status == "PENDING"


def test_expired_proposal_cannot_be_approved_and_can_be_closed(supervisor_context, monkeypatch):
    ctx = supervisor_context
    db = ctx["db"]
    controlled_proposal(ctx, monkeypatch)
    with supervisor_http_client(db, ctx["coordinator"]) as client:
        created = client.post("/ai/supervisor/proposals", json={"request_id": ctx["request_id"]})
        assert created.status_code == 201, created.text
        proposal = created.json()
        run = db.query(AgentRun).filter_by(workflow_id=proposal["workflow_id"]).one()
        run.input_data = {**run.input_data, "expires_at": (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()}
        db.flush()
        assert client.patch(f"/approvals/{proposal['id']}/decision", json={"decision": "APPROVED"}).status_code == 409
        expired = client.post(f"/approvals/{proposal['id']}/expire")
        assert expired.status_code == 200, expired.text
        assert expired.json()["status"] == "EXPIRED"
        assert client.get(f"/approvals/{proposal['id']}/workflow").json()["status"] == "EXPIRED"
        assert client.post(f"/approvals/{proposal['id']}/expire").status_code == 409
        allocation = client.post("/allocations/", json={"request_id": ctx["request_id"], **proposal["proposed_plan"]})
        assert allocation.status_code == 409
