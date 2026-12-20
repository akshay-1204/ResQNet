"""Revalidate persisted policy citations before allocation approval executes."""
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.models.models import (
    AgentRun, ApprovalRequest, DisasterEvent, Document, DocumentChunk,
    DocumentVersion, ReliefRequest, User,
)


class StalePolicyEvidence(ValueError):
    """A cited policy chunk is no longer current and applicable."""


def _date(value):
    if value is None:
        return None
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _scope_matches(metadata: dict, request: ReliefRequest, disaster: DisasterEvent) -> bool:
    scope = (metadata.get("scope_level") or "GLOBAL").upper()
    if scope in {"GLOBAL", "NATIONAL"}:
        return True
    state = request.state or disaster.state
    district = request.district or disaster.district
    locality = request.locality or disaster.locality
    expected = {"STATE": (state,), "DISTRICT": (state, district), "LOCAL": (state, district, locality)}.get(scope)
    if expected is None or any(not item for item in expected):
        return False
    keys = {"STATE": ("state",), "DISTRICT": ("state", "district"), "LOCAL": ("state", "district", "locality")}[scope]
    return all(str(metadata.get(key) or "").strip().casefold() == str(value).strip().casefold()
               for key, value in zip(keys, expected))


def validate_current_policy_evidence(db: Session, approval: ApprovalRequest) -> None:
    """Fail closed when any cited policy is no longer active/applicable.

    Empty RAG results remain a documented human-review path. This validator
    checks only citations persisted with the exact completed workflow run.
    It locks document/version rows until the approval transaction finishes so
    a concurrent activation cannot invalidate evidence mid-execution.
    """
    runs = db.query(AgentRun).filter_by(
        workflow_id=approval.workflow_id, request_id=approval.request_id,
        agent_name="SUPERVISOR", execution_status="COMPLETED",
    ).limit(2).all()
    if len(runs) != 1 or not isinstance(runs[0].output_data, dict):
        raise StalePolicyEvidence("Completed workflow evidence is unavailable")
    policy = runs[0].output_data.get("policy")
    if not isinstance(policy, dict) or not policy.get("evidence_found"):
        return
    sources = policy.get("sources")
    if not isinstance(sources, list) or not sources:
        raise StalePolicyEvidence("Policy evidence references are incomplete")
    request = db.get(ReliefRequest, approval.request_id)
    disaster = db.get(DisasterEvent, request.disaster_id) if request else None
    if request is None or disaster is None:
        raise StalePolicyEvidence("Request context is unavailable")
    actor_id = runs[0].input_data.get("initiated_by_user_id") if isinstance(runs[0].input_data, dict) else None
    actor = db.get(User, actor_id) if type(actor_id) is int else None
    if actor is None:
        raise StalePolicyEvidence("Proposal author context is unavailable")
    role = "NGO" if actor.role == "ORGANIZATION" else actor.role
    now = datetime.now(timezone.utc)
    category = str((request.assistance_type or [""])[0]).upper()
    disaster_type = str(disaster.disaster_type or "").upper()

    for source in sources:
        if not isinstance(source, dict):
            raise StalePolicyEvidence("Policy citation is malformed")
        try:
            document_id = int(source["document_id"])
            chunk_id = int(source["chunk_id"])
            version_number = int(source["document_version"])
        except (KeyError, TypeError, ValueError):
            raise StalePolicyEvidence("Policy citation is incomplete") from None
        # Match policy activation's lock order (document, then version) to
        # avoid a revalidation/activation deadlock. Chunk reads are immutable
        # for the lifetime of a version and do not need a write lock.
        document = db.query(Document).filter_by(id=document_id).with_for_update().first()
        version = db.query(DocumentVersion).filter_by(
            document_id=document_id, version_number=version_number,
            processing_status="COMPLETED", is_active=True,
        ).with_for_update().first()
        chunk = db.query(DocumentChunk).filter_by(
            id=chunk_id, document_id=document_id,
        ).first()
        if (chunk is None or version is None or document is None
                or chunk.document_version_id != version.id
                or document.active_version_id != version.id
                or document.archived_at is not None
                or document.document_status != "READY"):
            raise StalePolicyEvidence("Cited policy version is no longer active")
        if ((_date(document.effective_date) is not None and _date(document.effective_date) > now)
                or (_date(document.expiry_date) is not None and _date(document.expiry_date) <= now)):
            raise StalePolicyEvidence("Cited policy is outside its effective dates")
        metadata = version.metadata_json or {}
        roles = metadata.get("authorized_roles", [])
        normalized_roles = {"NGO" if str(value).upper() == "ORGANIZATION" else str(value).upper() for value in roles}
        disaster_types = [str(value).upper() for value in metadata.get("disaster_types", [])]
        policy_category = metadata.get("category")
        if (role not in normalized_roles
                or (disaster_types and disaster_type not in disaster_types)
                or (policy_category and category and str(policy_category).upper() != category)
                or not _scope_matches(metadata, request, disaster)):
            raise StalePolicyEvidence("Cited policy is no longer applicable to the request")
