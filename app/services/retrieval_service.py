"""Role and applicability filtered exact-cosine retrieval over PostgreSQL/pgvector."""
import math
import os
import re
from datetime import datetime, timezone

from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session

from app.models.models import (DisasterEvent, Document, DocumentChunk, DocumentChunkEmbedding, DocumentEmbeddingSet, DocumentVersion, ReliefRequest, User)
from app.services.embedding_service import generate_query_embedding, get_embedding_profile
from app.core.safe_tracing import record_metric, traced

PUBLIC_ROLES = {"CITIZEN", "VOLUNTEER", "NGO", "ADMIN", "RELIEF_COORDINATOR"}
_EMAIL = re.compile(r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b")
_PHONE = re.compile(r"(?<!\w)(?:\+?\d[\d ()-]{8,}\d)(?!\w)")
_LONG_ID = re.compile(r"(?<!\d)\d{12}(?!\d)")
_COORDINATE_PAIR = re.compile(r"(?<!\d)[+-]?\d{1,3}\.\d{3,}[,;/ ]+[+-]?\d{1,3}\.\d{3,}(?!\d)")


def redact_sensitive_query(value: str, private_values: list[str] | None = None) -> str:
    value = _EMAIL.sub("[REDACTED_EMAIL]", value)
    value = _LONG_ID.sub("[REDACTED_ID]", value)
    value = _PHONE.sub("[REDACTED_CONTACT]", value)
    value = _COORDINATE_PAIR.sub("[REDACTED_LOCATION]", value)
    for private_value in sorted((private_values or []), key=len, reverse=True):
        if isinstance(private_value, str) and len(private_value.strip()) >= 4:
            value = re.sub(re.escape(private_value.strip()), "[REDACTED_LOCATION]", value, flags=re.IGNORECASE)
    return value


def sanitize_policy_query(db: Session, query: str, current_user: User, relief_request_id: int | None) -> str:
    """Redact the owner's persisted incident address before provider calls."""
    private_values: list[str] = []
    if relief_request_id is not None:
        role = (current_user.role or "").upper()
        request_query = db.query(ReliefRequest).filter(ReliefRequest.id == relief_request_id)
        if role == "CITIZEN":
            request_query = request_query.join(ReliefRequest.citizen).filter(
                ReliefRequest.citizen.has(user_id=current_user.id)
            )
        elif role not in {"ADMIN", "RELIEF_COORDINATOR"}:
            request_query = request_query.filter(False)
        request = request_query.first()
        if request is not None and request.location:
            private_values.append(request.location)
    return redact_sensitive_query(query, private_values)


def _resolve_context(db: Session, user: User, *, disaster_id: int | None, relief_request_id: int | None,
                     assistance_category: str | None, state: str | None, district: str | None,
                     locality: str | None) -> dict:
    role = (user.role or "").upper()
    if role == "ORGANIZATION":
        role = "NGO"
    is_admin = role == "ADMIN"
    result = {
        "disaster_type": None,
        "category": assistance_category if is_admin else None,
        "state": state if is_admin else None,
        "district": district if is_admin else None,
        "locality": locality if is_admin else None,
        "sensitive_values": [],
    }
    if relief_request_id is not None:
        if role not in {"ADMIN", "CITIZEN", "RELIEF_COORDINATOR"}:
            raise PermissionError("Relief request context is unavailable")
        request = db.query(ReliefRequest).filter(ReliefRequest.id == relief_request_id).first()
        if request is None:
            raise PermissionError("Relief request unavailable")
        if role == "CITIZEN" and (request.citizen is None or request.citizen.user_id != user.id):
            raise PermissionError("Relief request unavailable")
        # Coordinators may retrieve policy only in the context of a persisted
        # relief request. They receive the same request-scoped filtering below;
        # arbitrary coordinator-supplied disaster/category context remains
        # restricted just like other non-admin context.
        if role != "ADMIN" and role not in {"CITIZEN", "VOLUNTEER", "NGO", "RELIEF_COORDINATOR"}:
            raise PermissionError("Role is not permitted to retrieve policy")
        disaster_id = request.disaster_id
        request_categories = request.assistance_type or []
        result["category"] = (request_categories[0] if request_categories else assistance_category)
        result["state"] = request.state
        result["district"] = request.district
        result["locality"] = request.locality
        if request.location:
            result["sensitive_values"].append(request.location)
    if disaster_id is not None:
        disaster = db.query(DisasterEvent).filter(DisasterEvent.id == disaster_id).first()
        if disaster is None:
            raise ValueError("Disaster context not found")
        if not is_admin and disaster.status not in {"ACTIVE", "RESPONSE"}:
            raise ValueError("Only active disaster policy context is available")
        result["disaster_type"] = disaster.disaster_type.upper()
        result["state"] = result["state"] or disaster.state
        result["district"] = result["district"] or disaster.district
        result["locality"] = result["locality"] or disaster.locality
        supported = [str(item).upper() for item in (disaster.supported_relief_categories or [])]
        if assistance_category and supported and assistance_category.upper() not in supported:
            raise ValueError("Assistance category is not supported by the disaster")
    return result


@traced("rag.retrieval")
def retrieve_relevant_chunks(
    db: Session,
    query: str,
    current_user: User,
    top_k: int = 5,
    organization_id: int | None = None,
    document_id: int | None = None,
    disaster_id: int | None = None,
    relief_request_id: int | None = None,
    assistance_category: str | None = None,
    state: str | None = None,
    district: str | None = None,
    locality: str | None = None,
    include_inactive: bool = False,
) -> list[dict]:
    if current_user is None or not current_user.is_active:
        raise PermissionError("Authentication is required for document retrieval")
    if not isinstance(query, str) or not query.strip():
        raise ValueError("Search query cannot be empty")
    if not isinstance(top_k, int) or isinstance(top_k, bool) or not 1 <= top_k <= 20:
        raise ValueError("top_k must be between 1 and 20")
    role = (current_user.role or "").upper()
    role = "NGO" if role == "ORGANIZATION" else role
    if role not in PUBLIC_ROLES:
        raise PermissionError("Role is not permitted to retrieve policy")
    if role != "ADMIN" and (include_inactive or organization_id is not None):
        raise PermissionError("Unrestricted retrieval is administrator-only")

    context = _resolve_context(
        db, current_user, disaster_id=disaster_id, relief_request_id=relief_request_id,
        assistance_category=assistance_category, state=state, district=district, locality=locality,
    )
    version_metadata = DocumentVersion.metadata_json
    authorized_docs = db.query(DocumentVersion.id).join(
        Document, Document.id == DocumentVersion.document_id
    ).filter(
        version_metadata["authorized_roles"].contains([role]),
        Document.archived_at.is_(None),
    )
    if not (include_inactive and role == "ADMIN"):
        authorized_docs = authorized_docs.filter(DocumentVersion.processing_status == "COMPLETED")
    if document_id is not None:
        authorized_docs = authorized_docs.filter(Document.id == document_id)
    if organization_id is not None:
        authorized_docs = authorized_docs.filter(Document.organization_id == organization_id)
    if not include_inactive or role != "ADMIN":
        authorized_docs = authorized_docs.filter(
            Document.active_version_id == DocumentVersion.id,
            DocumentVersion.is_active.is_(True),
            Document.document_status == "READY",
        )

    now = datetime.now(timezone.utc)
    authorized_docs = authorized_docs.filter(
        or_(Document.effective_date.is_(None), Document.effective_date <= now),
        or_(Document.expiry_date.is_(None), Document.expiry_date > now),
    )

    app = version_metadata
    scope = app["scope_level"].astext
    scope_filters = [or_(scope.is_(None), scope.in_(["GLOBAL", "NATIONAL"]))]
    if context["state"]:
        state_match = func.lower(app["state"].astext) == context["state"].strip().lower()
        scope_filters.append(and_(scope == "STATE", state_match))
        if context["district"]:
            district_match = func.lower(app["district"].astext) == context["district"].strip().lower()
            scope_filters.append(and_(scope == "DISTRICT", state_match, district_match))
            if context["locality"]:
                locality_match = func.lower(app["locality"].astext) == context["locality"].strip().lower()
                scope_filters.append(and_(scope == "LOCAL", state_match, district_match, locality_match))
    authorized_docs = authorized_docs.filter(or_(*scope_filters))
    if context["disaster_type"]:
        authorized_docs = authorized_docs.filter(
            or_(app["disaster_types"].is_(None), app["disaster_types"].astext == "[]",
                app["disaster_types"].contains([context["disaster_type"]]))
        )
    if context["category"]:
        authorized_docs = authorized_docs.filter(
            or_(
                app["category"].astext.is_(None),
                func.lower(app["category"].astext) == "general",
                func.lower(app["category"].astext) == context["category"].strip().lower(),
            )
        )

    if document_id is not None and not authorized_docs.first():
        raise PermissionError("Document not found or access denied")
    profile = get_embedding_profile(db)
    actual_vector_count = (
        db.query(func.count(DocumentChunkEmbedding.id))
        .filter(DocumentChunkEmbedding.embedding_set_id == DocumentEmbeddingSet.id)
        .correlate(DocumentEmbeddingSet).scalar_subquery()
    )
    base = (
        db.query(DocumentChunk, Document, DocumentVersion)
        .join(Document, Document.id == DocumentChunk.document_id)
        .join(DocumentVersion, DocumentVersion.id == DocumentChunk.document_version_id)
        .join(DocumentEmbeddingSet, DocumentEmbeddingSet.document_version_id == DocumentVersion.id)
        .join(DocumentChunkEmbedding, and_(
            DocumentChunkEmbedding.embedding_set_id == DocumentEmbeddingSet.id,
            DocumentChunkEmbedding.document_chunk_id == DocumentChunk.id,
        ))
        .filter(
            DocumentVersion.id.in_(authorized_docs),
            DocumentVersion.processing_status == "COMPLETED",
            DocumentChunk.document_version_id == DocumentVersion.id,
            DocumentEmbeddingSet.status == "READY",
            DocumentEmbeddingSet.provider == profile.provider,
            DocumentEmbeddingSet.model == profile.model,
            DocumentEmbeddingSet.dimensions == profile.dimensions,
            DocumentEmbeddingSet.expected_chunks == DocumentEmbeddingSet.embedded_chunks,
            DocumentChunkEmbedding.dimensions == profile.dimensions,
            actual_vector_count == DocumentEmbeddingSet.expected_chunks,
        )
    )
    if not (include_inactive and role == "ADMIN"):
        base = base.filter(
            DocumentVersion.id == Document.active_version_id,
            DocumentVersion.is_active.is_(True),
        )
    if not base.with_entities(DocumentChunk.id).first():
        return []
    safe_query = redact_sensitive_query(query.strip(), context["sensitive_values"])[:2000]
    query_embedding = generate_query_embedding(safe_query, profile=profile)
    cosine_distance = DocumentChunkEmbedding.embedding.cosine_distance(query_embedding)
    scored = base.add_columns(cosine_distance.label("distance"))
    # Exact vector ranking is kept as the primary retrieval path. PostgreSQL
    # full-text candidates add a bounded keyword signal for policy numbers.
    semantic_rows = scored.order_by(cosine_distance.asc()).limit(top_k * 4).all()
    lexical_query = func.websearch_to_tsquery("simple", safe_query)
    lexical_rank = func.ts_rank_cd(func.to_tsvector("simple", DocumentChunk.chunk_content), lexical_query)
    lexical_rows = (
        scored.add_columns(lexical_rank.label("keyword_rank"))
        .filter(lexical_rank > 0)
        .order_by(lexical_rank.desc())
        .limit(top_k * 4)
        .all()
    )
    lexical_ranks = {row[0].id: position for position, row in enumerate(lexical_rows, 1)}
    candidates = {row[0].id: row for row in semantic_rows}
    for row in lexical_rows:
        candidates.setdefault(row[0].id, row[:4])
    threshold = float(os.getenv("RESQNET_RAG_RELEVANCE_THRESHOLD", "0.15"))

    ranked = []
    for chunk, document, version, distance in candidates.values():
        if distance is None or not math.isfinite(distance):
            continue
        similarity = 1.0 - float(distance)
        lexical_position = lexical_ranks.get(chunk.id)
        lexical_score = (1.0 - (lexical_position - 1) / max(1, len(lexical_rows))) if lexical_position else 0.0
        if similarity < threshold and lexical_position is None:
            continue
        combined = 0.65 * max(0.0, min(1.0, similarity)) + 0.35 * lexical_score
        # The configured threshold applies to the score returned to callers,
        # not only to raw cosine similarity. Otherwise low-confidence semantic
        # matches can survive even when the combined ranking is below threshold.
        if combined < threshold:
            continue
        doc_meta = version.metadata_json or {}
        ranked.append((combined, {
            "chunk_id": chunk.id,
            "document_id": document.id,
            "document_name": doc_meta.get("document_name", document.document_name),
            "issuing_authority": doc_meta.get("issuing_authority", document.issuing_authority),
            "document_version": version.version_number,
            "version_label": doc_meta.get("version_label"),
            "page_number": chunk.page_number,
            "section_heading": chunk.section_heading,
            "source_locator": (chunk.chunk_metadata or {}).get("source_locator"),
            "source_url": doc_meta.get("source_url", document.source_url),
            "effective_date": doc_meta.get("effective_date", document.effective_date),
            "excerpt": chunk.chunk_content[:3000],
            "chunk_content": chunk.chunk_content[:3000],
            "similarity_score": combined,
            "semantic_similarity": similarity,
            "keyword_score": lexical_score,
            "applicability": {key: doc_meta.get(key) for key in ("category", "disaster_types", "scope_level", "state", "district", "locality")},
            "language": doc_meta.get("language", document.language),
        }))
    ranked.sort(key=lambda item: item[0], reverse=True)
    selected = [item[1] for item in ranked[:top_k]]
    record_metric("retrieved_chunks", len(selected))
    record_metric("evidence_found", bool(selected))
    return selected
