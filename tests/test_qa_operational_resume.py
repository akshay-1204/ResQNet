from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PRIVATE_RUNNER = ROOT / ".resqnet_qa_agentic_acceptance.py"
pytestmark = pytest.mark.skipif(
    not PRIVATE_RUNNER.is_file(),
    reason="owner-only QA acceptance runner is intentionally excluded from published CI",
)


def _operational_resume_source() -> str:
    source = PRIVATE_RUNNER.read_text(encoding="utf-8-sig")
    start = source.index("if resume_approved_operations:")
    end = source.index("if resume_pending_hitl:", start)
    return source[start:end]


def test_approved_operations_resume_is_guarded_and_reuses_existing_records():
    branch = _operational_resume_source()
    assert "RUN QA OPERATIONAL CONTINUATION" in branch
    assert "decision=\"APPROVED\"" in branch
    assert "checkpoint_state != \"APPROVED\"" in branch
    assert "len(allocations) != 1" in branch
    assert "len(reservations)" in branch
    assert "sum(int(item.quantity) for item in items) != 5" in branch
    assert 'initial_allocation_status == "COMPLETED"' in branch
    assert "len(assignments) != 1" in branch
    assert "/ai/supervisor/proposals" not in branch
    assert "resume_pending_hitl" not in branch


def test_operations_resume_uses_authorized_separate_dispatch_and_capture_delivery():
    branch = _operational_resume_source()
    assert 'headers("ADMIN")' in branch
    assert '"/allocations/assignments/{assignment_id}/accept"' in branch
    assert '"/allocations/assignments/{assignment_id}/start"' in branch
    assert '"/allocations/assignments/{assignment_id}/progress"' in branch
    assert '"/allocations/delivery-confirmations/manual"' in branch
    assert '"/notifications/{notification_id}/email/dispatch"' in branch
    assert 'RESQNET_EMAIL_TRANSPORT' in branch and '"CAPTURE"' in branch
    assert "status_code != 403" in branch
    assert "status_code != 404" in branch
    assert "qa-delivery-partial-{assignment_id}-{item_id}" in branch
    assert "qa-delivery-final-{assignment_id}-{item_id}" in branch
    assert 'movement_counts.get("DISPATCHED", 0) == 1' in branch
    assert "inventory_ledger_consistent" in branch
    assert "reservation_consumed" in branch
    assert "request_and_assignment_closed" in branch


def test_dispatched_resume_never_calls_dispatch_again_and_inspects_responder_refs():
    branch = _operational_resume_source()
    assert 'elif initial_allocation_status == "DISPATCHED"' in branch
    assert "already DISPATCHED; dispatch endpoint not called" in branch
    source = PRIVATE_RUNNER.read_text(encoding="utf-8-sig")
    assert "allocation_responder_refs:volunteer:" in source
    assert "proposal_responder_refs:volunteer:" in source
    assert "allocation has no responder reference; dispatch does not create assignments" in source


def test_read_only_responder_diagnostic_reports_matching_gates_without_mutation():
    source = PRIVATE_RUNNER.read_text(encoding="utf-8-sig")
    start = source.index('if "--inspect-approved-qa-operations" in sys.argv:')
    end = source.index('                else:\n                    checkpoint_count', start)
    diagnostic = source[start:end]
    assert 'SET TRANSACTION READ ONLY' in source
    for gate in (
        "current_match_candidates", "profile_gate", "availability_declarations",
        "status_available", "window_open", "capacity_available", "skill_match",
        "area_match", "confirmed_distance_available",
    ):
        assert gate in diagnostic
    assert "locations_and_actor_ids:withheld" in diagnostic
    assert "client.patch" not in diagnostic
    assert "client.post" not in diagnostic


def test_responder_lifecycle_is_confirmed_resumable_and_requires_real_match_before_decisions():
    source = (ROOT / ".resqnet_qa_agentic_acceptance.py").read_text(encoding="utf-8-sig")
    start = source.index("def run_responder_qa_lifecycle()")
    end = source.index("if responder_qa_lifecycle:\n    run_responder_qa_lifecycle()", start)
    branch = source[start:end]
    assert "RUN RESQNET QA RESPONDER LIFECYCLE" in branch
    assert '"/volunteers/me/disaster-availability/{event_id}"' in branch
    assert '"/relief-requests/"' in branch and '"Idempotency-Key"' in branch
    assert "match_resources(db, request_row, limit=100)" in branch
    assert 'approval.proposed_plan.get("volunteer_id") != volunteer_id' in branch
    assert "assignment_rows[0].volunteer_id != volunteer_id" in branch
    assert "completed Supervisor analysis exists without a reusable proposal" in branch
    assert 'initial_allocation_status' not in branch
    assert "dispatch endpoint not repeated" in branch
    assert "qa-responder-partial-" in branch and "qa-responder-final-" in branch
    assert "no new request created" in branch
    assert 'source.location_source != "MANUAL_COORDINATES"' in branch
    assert '"location_captured_at": datetime.now(timezone.utc).isoformat()' in branch
    assert "browser_GPS_claim=False" in branch
    assert "RESPONDER_REQUEST_PERSISTENCE_CHECK=" in branch
