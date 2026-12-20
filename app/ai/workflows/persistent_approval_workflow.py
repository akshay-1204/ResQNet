
import hashlib
import json

from sqlalchemy.orm import Session
from app.models.models import ApprovalRequest, User
from app.schemas.allocation import AllocationCreate
from langgraph.graph import StateGraph, START, END
from langgraph.types import interrupt
from langchain_core.runnables import RunnableConfig
from app.schemas.supervisor_checkpoint import (
    SupervisorCheckpointState,
)
from app.models.models import DisasterEvent, ReliefRequest
from app.services.relief_operations import match_resources
from app.services.disaster_operations import disaster_eligibility, allows_new_relief_requests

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
    Build a checkpoint-compatible approval workflow. Approval executes the
    exact approved allocation plan inside the caller's database transaction.

    The acting user must come from the authenticated
    API context, not the checkpoint or resume payload.

    After authorized approval is persisted, the graph executes the exact
    approved plan through the existing transactional allocation service.
    Dispatch remains a separate Administrator operation.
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

        if decision == "CHANGES_REQUESTED":
            return {
                "approval_decision": "CHANGES_REQUESTED",
                "workflow_status": "CHANGES_REQUESTED",
            }

        if decision == "APPROVED":
            approval = db.get(ApprovalRequest, state["approval_request_id"])
            if approval is None or not isinstance(approval.proposed_plan, dict):
                raise ValueError("Approved proposal is unavailable")
            plan = approval.proposed_plan
            if plan.get("proposal_version") != approval.id or plan.get("proposal_reference") != approval.workflow_id:
                raise ValueError("Proposal version binding is stale")
            request = db.query(ReliefRequest).filter_by(id=approval.request_id).with_for_update().one_or_none()
            disaster = db.query(DisasterEvent).filter_by(id=request.disaster_id).with_for_update().one_or_none() if request else None
            snapshot = plan.get("review_snapshot")
            if not request or not disaster or not isinstance(snapshot, dict):
                raise ValueError("Saved proposal review context is unavailable")
            saved_version = snapshot.get("disaster_config_version")
            if saved_version is not None and saved_version != disaster.zone_config_version:
                from fastapi import HTTPException
                raise HTTPException(status_code=409, detail="Disaster zone configuration changed; proposal requires renewed review")
            if not allows_new_relief_requests(disaster):
                from fastapi import HTTPException
                raise HTTPException(status_code=409, detail="Disaster is no longer accepting new allocations")
            context = {
                "latitude": request.latitude, "longitude": request.longitude,
                "accuracy_m": request.location_accuracy_m, "captured_at": request.location_captured_at,
                "source": request.location_source, "confirmed": request.location_confirmed,
                "state": request.state, "district": request.district, "city": request.city,
                "mandal": request.mandal, "village": request.village, "ward": request.ward,
                "locality": request.locality, "postal_code": request.postal_code,
            }
            eligibility, _, _ = disaster_eligibility(
                db, disaster, context, request.assistance_type,
                require_fresh_capture=False,
            )
            if eligibility != "ELIGIBLE":
                from fastapi import HTTPException
                raise HTTPException(status_code=409, detail="Persisted incident eligibility changed or requires manual review")
            # Recompute authoritative candidates immediately before execution.
            # Exact refs are required; this path never substitutes a new match.
            current_matches = match_resources(db, request, limit=100)["candidates"]
            candidate_by_kind = {(c.get("kind"), c.get("inventory_id") or c.get("shelter_id") or c.get("volunteer_id") or c.get("vehicle_id")): c for c in current_matches}
            if plan.get("shelter_id") is not None and ("SHELTER", plan["shelter_id"]) not in candidate_by_kind:
                from fastapi import HTTPException
                raise HTTPException(status_code=409, detail="Approved shelter is no longer an eligible candidate")
            if plan.get("volunteer_id") is not None and ("VOLUNTEER", plan["volunteer_id"]) not in candidate_by_kind:
                from fastapi import HTTPException
                raise HTTPException(status_code=409, detail="Approved volunteer is no longer an eligible candidate")
            details = plan.get("allocation_details") if isinstance(plan.get("allocation_details"), dict) else {}
            for reservation in details.get("inventory_reservations", []):
                candidate = candidate_by_kind.get(("INVENTORY", reservation.get("inventory_id")))
                if not candidate or candidate.get("available_quantity", 0) < reservation.get("quantity", 0):
                    from fastapi import HTTPException
                    raise HTTPException(status_code=409, detail="Approved inventory offer or quantity is no longer available")
            vehicle_id = details.get("vehicle_id")
            if vehicle_id is not None and ("VEHICLE", vehicle_id) not in candidate_by_kind:
                from fastapi import HTTPException
                raise HTTPException(status_code=409, detail="Approved vehicle is no longer an eligible candidate")
            payload = AllocationCreate(
                request_id=approval.request_id,
                shelter_id=plan.get("shelter_id"),
                volunteer_id=plan.get("volunteer_id"),
                organization_id=plan.get("organization_id"),
                allocation_details=plan.get("allocation_details"),
            )
            actor = db.get(User, approval.approved_by)
            if actor is None or not actor.is_active or actor.role != "ADMIN":
                raise PermissionError("Only the approving administrator may execute the proposal")
            # Reuse Batch 7's locking, revalidation, reservations, ledger,
            # assignment and audit path. It participates in this transaction;
            # checkpoint and allocation commit together in the API operation.
            from app.api.routes.allocations import create_approved_allocation_transaction
            allocation = create_approved_allocation_transaction(
                payload, db, actor, commit=False,
            )
            return {
                "approval_decision": "APPROVED",
                "workflow_status": "APPROVED",
                "allocation_id": allocation.id,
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

