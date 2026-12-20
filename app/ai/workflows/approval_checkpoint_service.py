"""Run the existing approval graph in the caller's database transaction."""

from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.types import Command
from sqlalchemy.orm import Session

from app.ai.workflows.persistent_approval_workflow import build_persistent_approval_workflow
from app.models.models import ApprovalRequest
from app.schemas.allocation_agent import AllocationAgentResult
from app.core.safe_tracing import traced


def allocation_recommendation_plan(allocation: AllocationAgentResult, *,
                                   review_snapshot: dict | None = None,
                                   proposal_version: int | None = None,
                                   workflow_reference: str | None = None) -> dict:
    """Convert the saved, validated recommendation to the reviewable plan."""
    reservations = [
        {"inventory_id": item.inventory_id, "quantity": getattr(item, "proposed_quantity", item.requested_quantity)}
        for item in allocation.resources
    ]
    details = {"recommendation_summary": allocation.recommendation_summary}
    if reservations:
        details["inventory_reservations"] = reservations
    plan = {
        "shelter_id": allocation.shelter.shelter_id if allocation.shelter else None,
        "volunteer_id": allocation.volunteer.volunteer_id if allocation.volunteer else None,
        "allocation_details": details,
        "proposal_reference": workflow_reference or getattr(allocation, "workflow_reference", None),
        "review_snapshot": review_snapshot or (allocation.model_dump(mode="json") if hasattr(allocation, "model_dump") else {}),
    }
    if proposal_version is not None:
        plan["proposal_version"] = proposal_version
    return plan


def _graph(db: Session, approval: ApprovalRequest, actor_id: int):
    # SQLAlchemy and the checkpointer must share one psycopg connection so a
    # failed request rolls back both business records and checkpoints.
    connection = db.connection().connection.driver_connection
    saver = PostgresSaver(connection)
    workflow = build_persistent_approval_workflow(
        db, actor_id, approval.workflow_id, database_lock=saver.lock
    )
    return workflow.compile(checkpointer=saver)


def _config(approval: ApprovalRequest) -> dict:
    return {"configurable": {"thread_id": approval.workflow_id}}


@traced("workflow.approval_start")
def start_approval_checkpoint(db: Session, approval: ApprovalRequest, actor_id: int) -> None:
    graph = _graph(db, approval, actor_id)
    config = _config(approval)
    if graph.get_state(config).values:
        raise ValueError("Workflow already exists")
    result = graph.invoke({
        "workflow_id": approval.workflow_id,
        "request_id": approval.request_id,
        "approval_request_id": approval.id,
        "initiated_by_user_id": actor_id,
        "approval_decision": "PENDING",
        "workflow_status": "ANALYZING",
    }, config=config, durability="sync")
    if "__interrupt__" not in result:
        raise ValueError("Workflow did not pause for review")


@traced("workflow.approval_resume")
def resume_approval_checkpoint(db: Session, approval: ApprovalRequest, actor_id: int) -> str:
    graph = _graph(db, approval, actor_id)
    config = _config(approval)
    snapshot = graph.get_state(config)
    if snapshot.next != ("await_human_approval",):
        raise ValueError("Workflow is not awaiting review")
    result = graph.invoke(Command(resume=True), config=config, durability="sync")
    if result.get("workflow_status") != approval.decision:
        raise ValueError("Workflow decision does not match recorded review")
    return result["workflow_status"]


def get_approval_checkpoint_state(db: Session, approval: ApprovalRequest, actor_id: int) -> str:
    snapshot = _graph(db, approval, actor_id).get_state(_config(approval))
    return snapshot.values.get("workflow_status", "NOT_STARTED")
