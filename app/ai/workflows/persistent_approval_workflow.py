
import hashlib
import json

from sqlalchemy.orm import Session
from app.models.models import ApprovalRequest
from langchain_core.runnables import RunnableConfig

from langgraph.graph import StateGraph, START, END
from langgraph.types import interrupt
from langchain_core.runnables import RunnableConfig
from app.schemas.supervisor_checkpoint import (
    SupervisorCheckpointState,
)

from app.ai.workflows.approval_gate import (
    verify_checkpoint_approval,
)


def build_persistent_approval_workflow(
    db: Session,
    acting_user_id: int,
    expected_workflow_id: str,
    database_lock=None,
):
    """
    Build a checkpoint-compatible, read-only approval workflow.

    The acting user must come from the authenticated
    API context, not the checkpoint or resume payload.

    The graph never creates allocations or reserves
    inventory and shelter capacity.
    """

    if type(acting_user_id) is not int or acting_user_id <= 0:
        raise PermissionError("Invalid authenticated actor")

    if (
        not isinstance(expected_workflow_id, str)
        or not expected_workflow_id.strip()
        or len(expected_workflow_id) > 100
    ):
        raise ValueError("Invalid expected workflow ID")

    def get_proposal_fingerprint(state):
        approval_id = state.get("approval_request_id")

        if type(approval_id) is not int or approval_id <= 0:
            raise ValueError("Invalid approval ID")

        approval = db.get(ApprovalRequest, approval_id)

        if approval is None or not isinstance(
            approval.proposed_plan, dict
        ):
            raise ValueError("Invalid approval proposal")

        serialized = json.dumps(
            approval.proposed_plan,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )

        return hashlib.sha256(
            serialized.encode("utf-8")
        ).hexdigest()

    def verify_thread_identity(
        state: SupervisorCheckpointState,
        config: RunnableConfig,
    ) -> None:
        active_thread_id = config.get(
            "configurable", {}
        ).get("thread_id")

        if (
            active_thread_id != expected_workflow_id
            or state.get("workflow_id") != expected_workflow_id
        ):
            raise ValueError(
                "Checkpoint thread identity mismatch"
            )

    def validate_approval(
        state: SupervisorCheckpointState,
        config: RunnableConfig,
    ) -> dict:
        verify_thread_identity(state, config)

        decision = verify_checkpoint_approval(
            db=db,
            state=state,
            acting_user_id=acting_user_id,
        )

        if decision != "PENDING":
            raise ValueError(
                "New approval workflow must start pending"
            )

        return {
            "approval_decision": "PENDING",
            "workflow_status": "AWAITING_APPROVAL",
            "proposal_sha256": get_proposal_fingerprint(state),
        }

    def await_human_approval(
        state: SupervisorCheckpointState,
        config: RunnableConfig,
    ) -> dict:
        verify_thread_identity(state, config)
        # Interrupt persists the workflow before a decision.
        # The resume payload is NOT trusted as authorization.
        interrupt({
            "workflow_id": state["workflow_id"],
            "request_id": state["request_id"],
            "approval_request_id": state["approval_request_id"],
            "message": "Awaiting recorded human approval",
        })

        # Verify identity again after resuming.
        verify_thread_identity(state, config)

        expected_fingerprint = state.get("proposal_sha256")

        if (
            not isinstance(expected_fingerprint, str)
            or expected_fingerprint != get_proposal_fingerprint(state)
        ):
            raise ValueError(
                "Approval proposal changed during workflow"
            )

        # Always read the actual decision from PostgreSQL.
        decision = verify_checkpoint_approval(
            db=db,
            state=state,
            acting_user_id=acting_user_id,
        )

        if decision == "PENDING":
            raise ValueError(
                "Approval is still pending in PostgreSQL"
            )

        if decision == "EXPIRED":
            return {"approval_decision": "EXPIRED", "workflow_status": "EXPIRED"}

        if decision == "REJECTED":
            return {
                "approval_decision": "REJECTED",
                "workflow_status": "REJECTED",
            }

        # Approved means human review was verified.
        # It does NOT execute an allocation.
        if decision == "APPROVED":
            return {
                "approval_decision": "APPROVED",
                "workflow_status": "APPROVED",
            }

        raise ValueError("Unsupported approval decision")

    workflow = StateGraph(SupervisorCheckpointState)

    def synchronized(node):
        if database_lock is None:
            return node

        def run(state: SupervisorCheckpointState, config: RunnableConfig) -> dict:
            # LangGraph may save checkpoints while another thread runs a node.
            # Both use the same connection, so serialize their database work.
            with database_lock:
                return node(state, config)

        return run

    workflow.add_node(
        "validate_approval",
        synchronized(validate_approval),
    )

    workflow.add_node(
        "await_human_approval",
        synchronized(await_human_approval),
    )

    workflow.add_edge(START, "validate_approval")

    workflow.add_edge(
        "validate_approval",
        "await_human_approval",
    )

    workflow.add_edge(
        "await_human_approval",
        END,
    )

    # The caller supplies the PostgreSQL checkpointer.
    return workflow

