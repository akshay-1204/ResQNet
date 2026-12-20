from datetime import datetime, timezone

import pytest

from app.ai.workflows.approval_checkpoint_service import (
    get_approval_checkpoint_state,
    resume_approval_checkpoint,
    start_approval_checkpoint,
)
from app.models.models import ReliefRequest
from test_approval_gate import approval_gate_context


@pytest.mark.parametrize("decision", ["APPROVED", "REJECTED"])
def test_checkpoint_uses_business_transaction(approval_gate_context, decision):
    ctx = approval_gate_context
    db, approval, actor = ctx["db"], ctx["approval"], ctx["coordinator_id"]
    start_approval_checkpoint(db, approval, actor)
    assert get_approval_checkpoint_state(db, approval, actor) == "AWAITING_APPROVAL"
    approval.decision = decision
    approval.approved_by = actor
    approval.decided_at = datetime.now(timezone.utc)
    if decision == "APPROVED":
        db.get(ReliefRequest, ctx["request_id"]).status = "APPROVED"
    db.flush()
    assert resume_approval_checkpoint(db, approval, actor) == decision
    assert get_approval_checkpoint_state(db, approval, actor) == decision
    with pytest.raises(ValueError, match="not awaiting"):
        resume_approval_checkpoint(db, approval, actor)
