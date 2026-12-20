
from datetime import datetime, timezone
import logging

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.database.db import get_db
from app.models.models import AgentRun, ApprovalRequest, ReliefRequest, User, Citizen, DisasterEvent
from app.ai.workflows.approval_checkpoint_service import (
    allocation_recommendation_plan, get_approval_checkpoint_state,
    resume_approval_checkpoint, start_approval_checkpoint,
)
from app.schemas.allocation_agent import AllocationAgentResult
from app.schemas.approval import (
    ApprovalRequestCreate,
    ApprovalDecisionUpdate,
    ApprovalRequestResponse
)
from app.core.dependencies import require_roles
from app.api.routes.audit_logs import record_audit_log
from app.services.notification_service import create_notification
from app.services.relief_requests import append_authorized_workflow_status
from app.services.disaster_operations import classify_for_disaster

router = APIRouter(
    prefix="/approvals",
    tags=["Approval Requests"]
)
logger = logging.getLogger(__name__)


def supervisor_review_metadata(db: Session, approval: ApprovalRequest) -> tuple[AgentRun | None, dict]:
    runs = db.query(AgentRun).filter_by(
        workflow_id=approval.workflow_id, request_id=approval.request_id,
        agent_name="SUPERVISOR", execution_status="COMPLETED",
    ).limit(2).all()
    if len(runs) > 1:
        raise HTTPException(status_code=409, detail="Ambiguous Supervisor workflow")
    if not runs:
        return None, {}
    metadata = runs[0].input_data
    if metadata is None:
        return runs[0], {}  # Legacy proposals have no deadline or assignment.
    if not isinstance(metadata, dict):
        raise HTTPException(status_code=409, detail="Invalid review metadata")
    return runs[0], metadata


def review_deadline(metadata: dict) -> datetime | None:
    value = metadata.get("expires_at")
    if value is None:
        return None
    try:
        deadline = datetime.fromisoformat(value)
        if deadline.tzinfo is None or deadline.utcoffset() is None:
            raise ValueError("Timezone required")
        return deadline
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=409, detail="Invalid review deadline") from exc


# 1. Create an approval request
@router.post(
    "/",
    response_model=ApprovalRequestResponse,
    status_code=status.HTTP_201_CREATED
)
def create_approval_request(
    payload: ApprovalRequestCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    )
):
    # Lock the relief request to serialize approval proposals.
    relief_request = (
        db.query(ReliefRequest)
        .filter(ReliefRequest.id == payload.request_id)
        .with_for_update()
        .first()
    )

    if relief_request is None:
        raise HTTPException(
            status_code=404,
            detail="Relief request not found"
        )

    if payload.approval_type == "ALLOCATION":

        if relief_request.status not in (
            "SUBMITTED",
            "PENDING",
            "PENDING_ANALYSIS",
            "MANUAL_REVIEW",
            "UNDER_REVIEW",
        ):
            raise HTTPException(
                status_code=409,
                detail=(
                    "Relief request is not eligible "
                    "for a new allocation approval"
                ),
            )

        existing_approval = (
            db.query(ApprovalRequest)
            .filter(
                ApprovalRequest.request_id == payload.request_id,
                ApprovalRequest.approval_type == "ALLOCATION",
                ApprovalRequest.decision.in_(
                    ["PENDING", "APPROVED"]
                ),
            )
            .first()
        )

        if existing_approval is not None:
            raise HTTPException(
                status_code=409,
                detail=(
                    "An active or approved allocation "
                    "proposal already exists for this request"
                ),
            )

        # Allocation plans must originate from one completed server-side
        # Supervisor run; callers cannot submit arbitrary plans for approval.
        runs = db.query(AgentRun).filter_by(
            workflow_id=payload.workflow_id, request_id=payload.request_id,
            agent_name="SUPERVISOR", execution_status="COMPLETED",
        ).limit(2).all()
        if len(runs) != 1 or not isinstance(runs[0].output_data, dict):
            raise HTTPException(status_code=409, detail="A unique completed Supervisor recommendation is required")
        try:
            allocation = AllocationAgentResult.model_validate(runs[0].output_data.get("allocation"))
            saved_plan = allocation_recommendation_plan(allocation, review_snapshot=runs[0].output_data,
                                                        workflow_reference=payload.workflow_id)
            if isinstance(runs[0].input_data, dict) and runs[0].input_data.get("vehicle_id") is not None:
                saved_plan["allocation_details"]["vehicle_id"] = runs[0].input_data["vehicle_id"]
                cargo_weight = runs[0].input_data.get("vehicle_cargo_weight_kg")
                if cargo_weight is not None and saved_plan["allocation_details"].get("inventory_reservations"):
                    saved_plan["allocation_details"]["cargo_weight_kg"] = cargo_weight
            if allocation.request_id != payload.request_id or saved_plan != payload.proposed_plan:
                raise ValueError("recommendation mismatch")
        except (TypeError, ValueError):
            raise HTTPException(status_code=409, detail="Proposal does not match the saved Supervisor recommendation") from None

    approval_request = ApprovalRequest(
        workflow_id=payload.workflow_id,
        request_id=payload.request_id,
        approval_type=payload.approval_type,
        proposed_plan=payload.proposed_plan,
        decision="PENDING",
    )

    db.add(approval_request)

    try:
        db.flush()
        if approval_request.approval_type == "ALLOCATION":
            approval_request.proposed_plan = {**approval_request.proposed_plan, "proposal_version": approval_request.id}
            db.flush()
        supervisor_run = db.query(AgentRun.id).filter_by(
            workflow_id=payload.workflow_id, request_id=payload.request_id,
            agent_name="SUPERVISOR", execution_status="COMPLETED",
        ).first()
        if supervisor_run:
            if relief_request.status != "AWAITING_APPROVAL":
                from app.services.relief_requests import record_status_transition
                record_status_transition(
                    db, relief_request, target="AWAITING_APPROVAL",
                    actor_id=current_user.id,
                    reason="Allocation proposal submitted for human review",
                )
            start_approval_checkpoint(db, approval_request, current_user.id)
            record_audit_log(db, current_user.id, "WORKFLOW_PAUSED", "ApprovalRequest", approval_request.id)
            _, metadata = supervisor_review_metadata(db, approval_request)
        db.commit()
    except Exception:
        db.rollback()
        raise

    db.refresh(approval_request)

    if supervisor_run:
        try:
            _, metadata = supervisor_review_metadata(db, approval_request)
            reviewer_id = metadata.get("reviewer_id")
            if type(reviewer_id) is int:
                from app.ai.agents.notification_agent import analyze_notification_request
                draft = analyze_notification_request(
                    db, request_id=approval_request.request_id, user_id=reviewer_id,
                    notification_type="PROPOSAL_AWAITING_APPROVAL",
                )
                create_notification(
                    db, user_id=reviewer_id, request_id=approval_request.request_id,
                    event_key=f"approval_requested:{approval_request.id}:user:{reviewer_id}",
                    notification_type="APPROVAL_REQUESTED",
                    title=draft.notification_draft.title, message=draft.notification_draft.message,
                    send_email=True,
                )
                db.commit()
        except Exception:
            db.rollback()
            logger.error("Approval notification enqueue failed; persisted proposal remains available")

    return approval_request


@router.get("/{approval_id}/workflow")
def get_workflow_state(
    approval_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("ADMIN", "RELIEF_COORDINATOR")),
):
    approval = db.get(ApprovalRequest, approval_id)
    if approval is None:
        raise HTTPException(status_code=404, detail="Approval request not found")
    supervisor_run, metadata = supervisor_review_metadata(db, approval)
    if not supervisor_run:
        return {"workflow_id": approval.workflow_id, "status": "NOT_MANAGED"}
    return {
        "workflow_id": approval.workflow_id,
        "status": get_approval_checkpoint_state(db, approval, current_user.id),
        "reviewer_id": metadata.get("reviewer_id"),
        "expires_at": metadata.get("expires_at"),
    }


@router.post("/{approval_id}/expire")
def expire_approval(
    approval_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("ADMIN", "RELIEF_COORDINATOR")),
):
    approval = db.query(ApprovalRequest).filter(
        ApprovalRequest.id == approval_id
    ).with_for_update().first()
    if approval is None:
        raise HTTPException(status_code=404, detail="Approval request not found")
    if approval.decision != "PENDING":
        raise HTTPException(status_code=409, detail="Approval is already decided")
    run, metadata = supervisor_review_metadata(db, approval)
    deadline = review_deadline(metadata)
    now = datetime.now(timezone.utc)
    if run is None or deadline is None or now < deadline:
        raise HTTPException(status_code=409, detail="Approval has not expired")
    try:
        approval.decision = "EXPIRED"
        approval.decided_at = now
        approval.remarks = "Review deadline expired"
        db.flush()
        resume_approval_checkpoint(db, approval, current_user.id)
        record_audit_log(db, current_user.id, "APPROVAL_EXPIRED", "ApprovalRequest", approval.id)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {"workflow_id": approval.workflow_id, "status": "EXPIRED"}


@router.post("/{approval_id}/workflow/start")
def start_legacy_workflow(
    approval_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("ADMIN", "RELIEF_COORDINATOR")),
):
    """Recover a pending proposal only if its saved recommendation matches."""
    approval = db.query(ApprovalRequest).filter(
        ApprovalRequest.id == approval_id
    ).with_for_update().first()
    if approval is None:
        raise HTTPException(status_code=404, detail="Approval request not found")
    if approval.decision != "PENDING" or approval.approval_type != "ALLOCATION":
        raise HTTPException(status_code=409, detail="Only pending allocation proposals can be recovered")
    runs = db.query(AgentRun).filter_by(
        workflow_id=approval.workflow_id, request_id=approval.request_id,
        agent_name="SUPERVISOR", execution_status="COMPLETED",
    ).limit(2).all()
    if len(runs) != 1 or not isinstance(runs[0].output_data, dict):
        raise HTTPException(status_code=409, detail="A unique saved Supervisor recommendation is required")
    try:
        allocation = AllocationAgentResult.model_validate(runs[0].output_data.get("allocation"))
        saved_plan = allocation_recommendation_plan(allocation, review_snapshot=runs[0].output_data,
                                                    proposal_version=approval.id, workflow_reference=approval.workflow_id)
        if isinstance(runs[0].input_data, dict) and runs[0].input_data.get("vehicle_id") is not None:
            saved_plan["allocation_details"]["vehicle_id"] = runs[0].input_data["vehicle_id"]
        if allocation.request_id != approval.request_id or saved_plan != approval.proposed_plan:
            raise ValueError("Saved recommendation does not match proposal")
        start_approval_checkpoint(db, approval, current_user.id)
        record_audit_log(db, current_user.id, "WORKFLOW_RECOVERED", "ApprovalRequest", approval.id)
        db.commit()
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Proposal cannot be safely recovered") from exc
    except Exception:
        db.rollback()
        raise
    return {"workflow_id": approval.workflow_id, "status": "AWAITING_APPROVAL"}


# 2. Get all approval requests
@router.get(
    "/",
    response_model=list[ApprovalRequestResponse]
)
def get_all_approval_requests(
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    )
):
    return db.query(ApprovalRequest).order_by(
        ApprovalRequest.created_at.desc()
    ).all()


# 3. Get pending approval requests
# Keep this route before /{approval_id}.
@router.get(
    "/pending",
    response_model=list[ApprovalRequestResponse]
)
def get_pending_approval_requests(
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    )
):
    return db.query(ApprovalRequest).filter(
        ApprovalRequest.decision == "PENDING"
    ).order_by(
        ApprovalRequest.created_at.asc()
    ).all()


# 4. Get approval requests decided by the current user
@router.get(
    "/my-decisions",
    response_model=list[ApprovalRequestResponse]
)
def get_my_approval_decisions(
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    )
):
    return db.query(ApprovalRequest).filter(
        ApprovalRequest.approved_by == current_user.id,
        ApprovalRequest.decision.in_(["APPROVED", "REJECTED", "CHANGES_REQUESTED"])
    ).order_by(
        ApprovalRequest.decided_at.desc()
    ).all()


# 5. Get an approval request by ID
@router.get("/{approval_id}/review")
def get_approval_review_bundle(
    approval_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("ADMIN")),
):
    """Return the exact proposal version and bounded review evidence."""
    approval = db.get(ApprovalRequest, approval_id)
    if approval is None:
        raise HTTPException(status_code=404, detail="Approval request not found")
    runs = db.query(AgentRun).filter_by(
        workflow_id=approval.workflow_id, request_id=approval.request_id,
        agent_name="SUPERVISOR", execution_status="COMPLETED",
    ).limit(2).all()
    if len(runs) != 1:
        raise HTTPException(status_code=409, detail="Workflow evidence is unavailable or ambiguous")
    output = runs[0].output_data if isinstance(runs[0].output_data, dict) else {}
    policy = output.get("policy") if isinstance(output.get("policy"), dict) else None
    volunteer_output = output.get("volunteer") if isinstance(output.get("volunteer"), dict) else None
    if volunteer_output:
        volunteer_output = dict(volunteer_output)
        volunteer_output["recommended_volunteers"] = [
            {key: value for key, value in candidate.items() if key != "user_id"}
            for candidate in volunteer_output.get("recommended_volunteers", [])
            if isinstance(candidate, dict)
        ]
    intake = output.get("intake") if isinstance(output.get("intake"), dict) else None
    return {
        "approval_id": approval.id,
        "proposal_version": approval.id,
        "workflow_id": approval.workflow_id,
        "request_id": approval.request_id,
        "decision": approval.decision,
        "proposed_plan": approval.proposed_plan,
        "recommendation_summary": (output.get("allocation") or {}).get("recommendation_summary"),
        "intake": intake,
        "volunteer_candidates": volunteer_output,
        "policy_evidence": policy.get("sources", []) if policy else [],
        "policy_evidence_found": bool(policy and policy.get("evidence_found")),
        "policy_limitation": None if policy and policy.get("evidence_found") else "No applicable policy evidence was recorded; apply authorized manual review.",
        "agent_status": runs[0].execution_status,
        "created_at": approval.created_at,
    }


@router.get(
    "/{approval_id}",
    response_model=ApprovalRequestResponse
)
def get_approval_request(
    approval_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    )
):
    approval_request = db.query(ApprovalRequest).filter(
        ApprovalRequest.id == approval_id
    ).first()

    if not approval_request:
        raise HTTPException(
            status_code=404,
            detail="Approval request not found"
        )

    return approval_request


# 6. Approve or reject an approval request
@router.patch(
    "/{approval_id}/decision",
    response_model=ApprovalRequestResponse
)
def make_approval_decision(
    approval_id: int,
    payload: ApprovalDecisionUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("ADMIN", "RELIEF_COORDINATOR"))
):
    approval_request = (
        db.query(ApprovalRequest)
        .filter(ApprovalRequest.id == approval_id)
        .with_for_update()
        .first()
    )

    if not approval_request:
        raise HTTPException(
            status_code=404,
            detail="Approval request not found"
        )

    if approval_request.decision != "PENDING":
        expected = "CHANGES_REQUESTED" if payload.decision == "REQUEST_REVISION" else payload.decision
        same_actor = approval_request.approved_by == current_user.id
        if approval_request.decision == expected and same_actor:
            if expected == "APPROVED" and approval_request.approval_type == "ALLOCATION":
                from app.models.models import Allocation
                committed = db.query(Allocation.id).filter_by(approval_request_id=approval_request.id).first()
                if committed is None:
                    raise HTTPException(status_code=409, detail="Recorded approval has no committed allocation; administrator recovery review is required")
            return approval_request
        raise HTTPException(status_code=409, detail="This approval request has already been decided")

    if approval_request.approval_type == "ALLOCATION" and current_user.role.upper() != "ADMIN":
        raise HTTPException(status_code=403, detail="Allocation approval requires an administrator with confirmed MFA")

    supervisor_run, metadata = supervisor_review_metadata(db, approval_request)
    reviewer_id = metadata.get("reviewer_id")
    if reviewer_id is not None and (type(reviewer_id) is not int or reviewer_id <= 0):
        raise HTTPException(status_code=409, detail="Invalid assigned reviewer")
    if reviewer_id is not None and reviewer_id != current_user.id:
        raise HTTPException(status_code=403, detail="This proposal is assigned to another reviewer")
    deadline = review_deadline(metadata)
    if deadline is not None and datetime.now(timezone.utc) >= deadline:
        raise HTTPException(status_code=409, detail="Approval deadline expired; expire the workflow before creating a new proposal")

    relief_request = db.query(ReliefRequest).filter(
        ReliefRequest.id == approval_request.request_id
    ).first()

    if not relief_request:
        raise HTTPException(
            status_code=404,
            detail="Related relief request not found"
        )

    uncertainty_requires_acknowledgment = False
    if approval_request.approval_type == "ALLOCATION" and payload.decision == "APPROVED":
        disaster = db.get(DisasterEvent, relief_request.disaster_id)
        if disaster is not None:
            location_context = {
                "latitude": relief_request.latitude,
                "longitude": relief_request.longitude,
                "accuracy_m": relief_request.location_accuracy_m,
                "captured_at": relief_request.location_captured_at,
                "source": relief_request.location_source,
                "confirmed": relief_request.location_confirmed,
                "state": relief_request.state,
                "district": relief_request.district,
                "city": relief_request.city,
                "mandal": relief_request.mandal,
                "village": relief_request.village,
                "ward": relief_request.ward,
                "locality": relief_request.locality,
                "postal_code": relief_request.postal_code,
            }
            uncertainty_requires_acknowledgment = classify_for_disaster(
                disaster, location_context, require_fresh_capture=False,
            ).uncertain
        if uncertainty_requires_acknowledgment and not payload.location_uncertainty_acknowledged:
            raise HTTPException(
                status_code=422,
                detail="Explicit administrator acknowledgment of the uncertain incident location is required.",
            )

    if approval_request.approval_type == "ALLOCATION" and payload.decision == "APPROVED":
        from app.services.proposal_policy import StalePolicyEvidence, validate_current_policy_evidence
        try:
            validate_current_policy_evidence(db, approval_request)
        except StalePolicyEvidence:
            db.rollback()
            raise HTTPException(
                status_code=409,
                detail="Cited policy evidence changed or is no longer applicable; request a revised proposal before approval.",
            ) from None

    recorded_decision = "CHANGES_REQUESTED" if payload.decision == "REQUEST_REVISION" else payload.decision
    approval_request.decision = recorded_decision
    approval_request.approved_by = current_user.id
    approval_request.remarks = payload.remarks
    approval_request.decided_at = datetime.now(timezone.utc)

    # An approved plan allows the relief request to proceed
    # to the allocation stage.
    # Only an approved allocation workflow may advance
    # the relief request to APPROVED.
    if approval_request.approval_type == "ALLOCATION":
        if payload.decision == "APPROVED" and relief_request.status not in ("AWAITING_APPROVAL", "SUBMITTED", "PENDING", "PENDING_ANALYSIS", "MANUAL_REVIEW", "UNDER_REVIEW"):
            raise HTTPException(
                status_code=409,
                detail="Relief request cannot be approved in its current status",
            )

        if payload.decision == "APPROVED":
            previous_status = relief_request.status
            relief_request.status = "APPROVED"
            append_authorized_workflow_status(db, relief_request, previous_status=previous_status,
                new_status="APPROVED", actor_id=current_user.id, operation="human allocation approval")
        elif relief_request.status == "AWAITING_APPROVAL":
            previous_status = relief_request.status
            relief_request.status = "MANUAL_REVIEW"
            append_authorized_workflow_status(db, relief_request, previous_status=previous_status,
                new_status="MANUAL_REVIEW", actor_id=current_user.id,
                operation="allocation proposal rejection" if recorded_decision == "REJECTED" else "allocation proposal revision")

    record_audit_log(
     db=db,
        user_id=current_user.id,
        action="APPROVAL_DECIDED",
        entity_type="ApprovalRequest",
        entity_id=approval_request.id,
        description=(
            f"Decision {payload.decision} recorded for "
            f"approval request {approval_request.id}, "
            f"related to relief request {approval_request.request_id}"
        ),
    )
    if uncertainty_requires_acknowledgment:
        record_audit_log(
            db=db,
            user_id=current_user.id,
            action="LOCATION_UNCERTAINTY_REVIEW_ACKNOWLEDGED",
            entity_type="ReliefRequest",
            entity_id=relief_request.id,
            description=(
                f"{relief_request.public_reference_id}: Administrator acknowledged "
                "the current uncertain location classification before allocation approval."
            ),
        )

    try:
        if supervisor_run:
            db.flush()
            workflow_status = resume_approval_checkpoint(db, approval_request, current_user.id)
            record_audit_log(db, current_user.id, "WORKFLOW_RESUMED", "ApprovalRequest", approval_request.id, workflow_status)
        db.commit()
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Workflow could not be resumed; review was not saved") from exc
    except HTTPException as exc:
        db.rollback()
        if (approval_request.approval_type == "ALLOCATION"
                and payload.decision == "APPROVED"
                and exc.status_code in {409, 422}):
            # Approval-time revalidation found changed or unsuitable state.
            # Record a revision requirement instead of leaving a stale plan
            # looking approved or silently substituting different resources.
            try:
                stale_approval = db.query(ApprovalRequest).filter_by(id=approval_id).with_for_update().one()
                stale_request = db.query(ReliefRequest).filter_by(id=stale_approval.request_id).with_for_update().one()
                stale_approval.decision = "CHANGES_REQUESTED"
                stale_approval.approved_by = current_user.id
                stale_approval.decided_at = datetime.now(timezone.utc)
                stale_approval.remarks = "Operational revalidation requires a revised proposal and new human review."
                previous_status = stale_request.status
                stale_request.status = "MANUAL_REVIEW"
                append_authorized_workflow_status(db, stale_request, previous_status=previous_status,
                    new_status="MANUAL_REVIEW", actor_id=current_user.id,
                    operation="allocation revalidation revision")
                record_audit_log(db, current_user.id, "APPROVAL_REVISION_REQUIRED", "ApprovalRequest",
                                 stale_approval.id, "Post-approval operational validation failed")
                db.flush()
                if supervisor_run:
                    resume_approval_checkpoint(db, stale_approval, current_user.id)
                db.commit()
            except Exception:
                db.rollback()
                logger.error("Unable to persist safe proposal revision after operational revalidation failure")
            raise HTTPException(status_code=409,
                detail="Operational conditions changed; the proposal requires revision and renewed administrator review.") from None
        raise
    except Exception:
        db.rollback()
        raise

    db.refresh(approval_request)

    # Notifications are post-commit side effects: failures must not roll back
    # an approved allocation or the persisted HITL decision.
    try:
        _, metadata = supervisor_review_metadata(db, approval_request)
        initiator_id = metadata.get("initiated_by_user_id")
        initiator = db.get(User, initiator_id) if type(initiator_id) is int else None
        if recorded_decision == "APPROVED" and approval_request.approval_type == "ALLOCATION":
            citizen = db.get(Citizen, relief_request.citizen_id)
            if citizen and citizen.user_id:
                from app.ai.agents.notification_agent import analyze_notification_request
                draft = analyze_notification_request(db, request_id=relief_request.id,
                                                    user_id=citizen.user_id,
                                                    notification_type="ALLOCATION_APPROVED")
                create_notification(db, user_id=citizen.user_id, request_id=relief_request.id,
                    event_key=f"allocation-approved:{approval_request.id}:user:{citizen.user_id}",
                    notification_type="ALLOCATION_APPROVED", title=draft.notification_draft.title,
                    message=draft.notification_draft.message, send_email=True)
        if recorded_decision == "CHANGES_REQUESTED" and initiator is not None and initiator.is_active:
            from app.ai.agents.notification_agent import analyze_notification_request
            draft = analyze_notification_request(
                db, request_id=approval_request.request_id, user_id=initiator.id,
                notification_type="PROPOSAL_REVISION_REQUESTED",
            )
            create_notification(
                db, user_id=initiator.id, request_id=approval_request.request_id,
                event_key=f"approval-revision:{approval_request.id}:user:{initiator.id}",
                notification_type="PROPOSAL_REVISION_REQUESTED",
                title=draft.notification_draft.title, message=draft.notification_draft.message,
                send_email=True,
            )
        elif initiator is not None and initiator.is_active:
            create_notification(db, user_id=initiator.id, request_id=approval_request.request_id,
                event_key=f"approval_decided:{approval_request.id}:user:{initiator.id}",
                notification_type="APPROVAL_DECIDED", title="Approval decision recorded",
                message=f"Approval #{approval_request.id} was {recorded_decision.lower()}.", send_email=True)
        db.commit()
    except Exception:
        db.rollback()
        logger.error("Post-decision notification enqueue failed; committed workflow remains intact")

    return approval_request
