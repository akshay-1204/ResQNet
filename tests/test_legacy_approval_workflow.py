from app.models.models import AgentRun, User
from test_approval_gate import approval_gate_context
from test_supervisor_integration import supervisor_http_client


def test_legacy_proposal_requires_matching_saved_recommendation(approval_gate_context):
    context = approval_gate_context
    db = context["db"]
    approval = context["approval"]
    actor = db.get(User, context["coordinator_id"])
    allocation = {
        "request_id": approval.request_id, "people_count": 3,
        "request_status": "PENDING", "recommendation_summary": "Test proposal",
        "shelter": None, "volunteer": None, "resources": [],
    }
    approval.proposed_plan = {
        "shelter_id": None, "volunteer_id": None,
        "allocation_details": {"recommendation_summary": "Different"},
    }
    db.add(AgentRun(workflow_id=approval.workflow_id, agent_name="SUPERVISOR",
                    request_id=approval.request_id, execution_status="COMPLETED",
                    output_data={"allocation": allocation}))
    db.commit()  # Commits only a savepoint; the outer test transaction rolls back.
    with supervisor_http_client(db, actor) as client:
        assert client.get(f"/approvals/{approval.id}/workflow").json()["status"] == "NOT_STARTED"
        response = client.post(f"/approvals/{approval.id}/workflow/start")
        assert response.status_code == 409
        approval.proposed_plan = {
            "shelter_id": None, "volunteer_id": None,
            "allocation_details": {"recommendation_summary": "Test proposal"},
        }
        db.flush()
        response = client.post(f"/approvals/{approval.id}/workflow/start")
        assert response.status_code == 200, response.text
        assert response.json()["status"] == "AWAITING_APPROVAL"
        assert client.post(f"/approvals/{approval.id}/workflow/start").status_code == 409
        assert client.patch(f"/approvals/{approval.id}/decision", json={"decision": "REJECTED"}).status_code == 200
        assert client.get(f"/approvals/{approval.id}/workflow").json()["status"] == "REJECTED"
