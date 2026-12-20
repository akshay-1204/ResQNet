import json
import os
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.core.dependencies import get_current_user, require_roles
from app.database.db import get_db
from app.models.models import (AuditLog, Document, DocumentChunk, DocumentEmbeddingSet,
                               DocumentVersion, EmbeddingProviderSetting, IngestionJob, User)
from app.schemas.document import DocumentResponse, DocumentUpdate, DocumentChunkResponse
from app.schemas.knowledge import KnowledgeMetadata, DocumentMetadataUpdate, EmbeddingProviderUpdate
from app.services.document_security import (
    validate_document_bytes, safe_original_filename,
    max_document_bytes, max_document_batch_files,
)
from app.services.document_storage import DocumentStorageError, read_document
from app.services.knowledge_service import (
    create_policy_document, process_policy_ingestion, retry_ingestion,
    cancel_ingestion, activate_policy_version, archive_policy_document,
    restore_archived_policy_for_review, authorized_document_stats, reembed_document_version,
)
from app.services.embedding_catalog import lock_embedding_profile
from app.services.embedding_service import EmbeddingProfile, get_embedding_profile, provider_health

router = APIRouter(prefix="/documents", tags=["Documents"])
DOCUMENT_MEDIA_TYPES = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


@router.get("/embedding-provider")
def get_embedding_provider(db: Session = Depends(get_db), _user: User = Depends(require_roles("ADMIN"))):
    profile = get_embedding_profile(db)
    return {"provider": profile.provider, "model": profile.model, "dimensions": profile.dimensions,
            "health": provider_health(db, probe=False)}


@router.put("/embedding-provider")
def update_embedding_provider(payload: EmbeddingProviderUpdate, db: Session = Depends(get_db),
                              _user: User = Depends(require_roles("ADMIN"))):
    lock_embedding_profile(db)
    if payload.provider == "GEMINI" and payload.model != "gemini-embedding-001":
        raise HTTPException(status_code=422, detail="Only the configured supported Gemini text embedding model is allowed")
    if payload.provider == "NVIDIA" and not payload.model.startswith("nvidia/"):
        raise HTTPException(status_code=422, detail="NVIDIA embedding model identifier is invalid")
    credential_name = "GEMINI_API_KEY" if payload.provider == "GEMINI" else "NVIDIA_API_KEY"
    if not os.getenv(credential_name, "").strip():
        raise HTTPException(status_code=409, detail={
            "code": "EMBEDDING_PROVIDER_CREDENTIALS_MISSING",
            "provider": payload.provider,
        })
    requested = EmbeddingProfile(payload.provider, payload.model, payload.dimensions)
    active_versions = (db.query(DocumentVersion)
        .join(Document, Document.active_version_id == DocumentVersion.id)
        .filter(Document.archived_at.is_(None), Document.document_status == "READY").all())
    incomplete = []
    for version in active_versions:
        embedding_set = db.query(DocumentEmbeddingSet).filter_by(
            document_version_id=version.id, provider=requested.provider,
            model=requested.model, dimensions=requested.dimensions, status="READY",
        ).first()
        if embedding_set is None or embedding_set.expected_chunks != embedding_set.embedded_chunks:
            incomplete.append(version.id)
            continue
        actual = db.query(DocumentChunkEmbedding.id).filter_by(embedding_set_id=embedding_set.id).count()
        if actual != embedding_set.expected_chunks:
            incomplete.append(version.id)
    if incomplete:
        raise HTTPException(status_code=409, detail={
            "code": "ACTIVE_POLICY_EMBEDDINGS_INCOMPLETE",
            "versions_requiring_reembedding": len(incomplete),
        })
    row = db.query(EmbeddingProviderSetting).filter_by(id=1).with_for_update().first()
    if row is None:
        row = EmbeddingProviderSetting(id=1, provider=payload.provider, model=payload.model,
                                       dimensions=payload.dimensions, updated_by=_user.id)
        db.add(row)
    else:
        row.provider = payload.provider
        row.model = payload.model
        row.dimensions = payload.dimensions
        row.updated_by = _user.id
        row.updated_at = datetime.now(timezone.utc)
    db.add(AuditLog(user_id=_user.id, action="EMBEDDING_PROVIDER_CHANGED",
                    entity_type="EMBEDDING_PROVIDER", entity_id=1,
                    description=f"Embedding retrieval/ingestion profile selected: {payload.provider}, {payload.model}, {payload.dimensions} dimensions."))
    db.commit()
    profile = get_embedding_profile(db)
    return {"provider": profile.provider, "model": profile.model, "dimensions": profile.dimensions,
            "health": provider_health(db, probe=False)}


@router.post("/{document_id}/versions/{version_id}/reembed")
def reembed_version(document_id: int, version_id: int, payload: EmbeddingProviderUpdate | None = Body(default=None), db: Session = Depends(get_db),
                    _user: User = Depends(require_roles("ADMIN"))):
    try:
        target = EmbeddingProfile(payload.provider, payload.model, payload.dimensions) if payload else None
        if target and target.provider == "GEMINI" and target.model != "gemini-embedding-001":
            raise ValueError("Unsupported Gemini embedding model")
        if target and target.provider == "NVIDIA" and not target.model.startswith("nvidia/"):
            raise ValueError("Invalid NVIDIA embedding model")
        return reembed_document_version(db, document_id, version_id, actor_user_id=_user.id, target_profile=target)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None


def validate_uploaded_document(file_content: bytes, extension: str):
    """Compatibility wrapper for existing document validation callers."""
    validate_document_bytes(file_content, extension)


def _metadata(document_name: str, document_type: str, access_level: str, metadata_json: str | None) -> KnowledgeMetadata:
    if metadata_json:
        try:
            raw = json.loads(metadata_json)
        except (TypeError, json.JSONDecodeError) as exc:
            raise HTTPException(status_code=422, detail="Document metadata must be valid JSON") from exc
        if not isinstance(raw, dict):
            raise HTTPException(status_code=422, detail="Document metadata must be an object")
        raw.setdefault("document_name", document_name)
        raw.setdefault("document_type", document_type)
        raw.setdefault("access_level", access_level)
    else:
        # Legacy clients create an unverified review candidate; this default
        # does not validate or activate a government policy.
        raw = {
            "document_name": document_name,
            "document_type": document_type,
            "access_level": access_level,
            "category": document_type.upper(),
            "issuing_authority": None,
            "scope_level": "NATIONAL",
            "authorized_roles": ["CITIZEN", "VOLUNTEER", "NGO", "ADMIN"],
        }
    try:
        return KnowledgeMetadata.model_validate(raw)
    except Exception as exc:
        raise HTTPException(status_code=422, detail="Document metadata is invalid") from exc


def _upload_one(db: Session, *, content: bytes, filename: str, content_type: str | None,
                metadata: KnowledgeMetadata, user: User, document_id: int | None = None):
    try:
        document, version, job = create_policy_document(
            db, content=content, filename=filename, content_type=content_type,
            metadata=metadata, uploaded_by=user.id, actor_user_id=user.id, document_id=document_id,
        )
        return document, version, job
    except ValueError as exc:
        message = str(exc)
        if "already been uploaded" in message:
            code = 409
        elif message.startswith("Only PDF") or "not a valid PDF" in message or "malformed or unreadable" in message or "MIME type" in message or "size limit" in message:
            code = 400
        else:
            code = 422
        raise HTTPException(status_code=code, detail=message) from exc
    except DocumentStorageError as exc:
        raise HTTPException(status_code=503, detail="Document storage is temporarily unavailable") from exc


@router.post("/upload", response_model=DocumentResponse, status_code=status.HTTP_201_CREATED)
async def upload_document(
    file: UploadFile = File(...),
    document_name: str = Form(...),
    document_type: str = Form(...),
    access_level: str = Form(default="PUBLIC_POLICY"),
    organization_id: int | None = Form(default=None),
    document_id: int | None = Form(default=None),
    metadata_json: str | None = Form(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("ADMIN")),
):
    if organization_id is not None:
        raise HTTPException(status_code=422, detail="Policy documents cannot be scoped to a private organization")
    original_name = safe_original_filename(file.filename)
    file_size_limit = max_document_bytes()
    content = await file.read(file_size_limit + 1)
    if len(content) > file_size_limit:
        raise HTTPException(status_code=413, detail="Document exceeds the configured size limit")
    metadata = _metadata(document_name, document_type, access_level, metadata_json)
    document, _version, _job = _upload_one(
        db, content=content, filename=original_name, content_type=file.content_type,
        metadata=metadata, user=current_user, document_id=document_id,
    )
    return document


@router.post("/upload-batch", status_code=status.HTTP_201_CREATED)
async def upload_document_batch(
    files: list[UploadFile] = File(...),
    metadata_json: str = Form(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("ADMIN")),
):
    batch_limit = max_document_batch_files()
    if not files or len(files) > batch_limit:
        raise HTTPException(status_code=422, detail=f"Upload between 1 and {batch_limit} documents per batch")
    try:
        base_metadata = KnowledgeMetadata.model_validate(json.loads(metadata_json))
    except Exception as exc:
        raise HTTPException(status_code=422, detail="Document metadata is invalid") from exc
    results = []
    for uploaded in files:
        filename = safe_original_filename(uploaded.filename)
        file_size_limit = max_document_bytes()
        content = await uploaded.read(file_size_limit + 1)
        if len(content) > file_size_limit:
            raise HTTPException(status_code=413, detail="A document exceeds the configured size limit")
        metadata = base_metadata.model_copy(update={"document_name": Path(filename).stem[:200] or base_metadata.document_name})
        document, version, job = _upload_one(
            db, content=content, filename=filename, content_type=uploaded.content_type,
            metadata=metadata, user=current_user,
        )
        results.append({"document_id": document.id, "version_id": version.id, "job_id": job.id, "status": job.status})
    return {"uploaded": len(results), "documents": results}


@router.get("/", response_model=list[DocumentResponse])
def get_documents(db: Session = Depends(get_db), _user: User = Depends(require_roles("ADMIN"))):
    return db.query(Document).order_by(Document.created_at.desc()).all()


@router.get("/statistics")
def get_knowledge_statistics(db: Session = Depends(get_db), _user: User = Depends(require_roles("ADMIN"))):
    stats = authorized_document_stats(db, actor_user_id=_user.id)
    stats["documents_by_category"] = [{"category": row[0], "count": row[1]} for row in stats["documents_by_category"]]
    stats["documents_by_scope"] = [{"scope": row[0], "count": row[1]} for row in stats["documents_by_scope"]]
    return stats


@router.get("/{document_id}/versions")
def get_document_versions(document_id: int, db: Session = Depends(get_db), _user: User = Depends(require_roles("ADMIN"))):
    if db.get(Document, document_id) is None:
        raise HTTPException(status_code=404, detail="Document not found")
    versions = db.query(DocumentVersion).filter_by(document_id=document_id).order_by(DocumentVersion.version_number.desc()).all()
    result = []
    for item in versions:
        job = db.query(IngestionJob).filter_by(document_version_id=item.id).order_by(IngestionJob.created_at.desc(), IngestionJob.id.desc()).first()
        sets = db.query(DocumentEmbeddingSet).filter_by(document_version_id=item.id).order_by(
            DocumentEmbeddingSet.created_at.desc(), DocumentEmbeddingSet.id.desc()).all()
        result.append({
            "id": item.id, "version_number": item.version_number, "file_hash": item.file_hash,
            "original_filename": item.original_filename, "processing_status": item.processing_status,
            "is_active": item.is_active, "activated_at": item.activated_at,
            "total_pages": item.total_pages, "extracted_pages": item.extracted_pages,
            "total_chunks": item.total_chunks, "embedded_chunks": item.embedded_chunks,
            "metadata": item.metadata_json, "created_at": item.created_at,
            "ingestion_job_id": job.id if job else None,
            "ingestion_job_status": job.status if job else None,
            "embedding_sets": [{"provider": row.provider, "model": row.model, "dimensions": row.dimensions,
                                "status": row.status, "expected_chunks": row.expected_chunks,
                                "embedded_chunks": row.embedded_chunks} for row in sets],
        })
    return result


@router.get("/jobs/{job_id}")
def get_ingestion_job(job_id: int, db: Session = Depends(get_db), _user: User = Depends(require_roles("ADMIN"))):
    job = db.get(IngestionJob, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Ingestion job not found")
    return {
        "id": job.id, "document_version_id": job.document_version_id, "status": job.status,
        "stage": job.stage, "total_pages": job.total_pages, "extracted_pages": job.extracted_pages,
        "total_chunks": job.total_chunks, "embedded_chunks": job.embedded_chunks,
        "retry_count": job.retry_count, "error_summary": job.error_summary,
        "started_at": job.started_at, "completed_at": job.completed_at, "created_at": job.created_at,
    }


@router.post("/jobs/{job_id}/retry")
def retry_document_ingestion(job_id: int, db: Session = Depends(get_db), _user: User = Depends(require_roles("ADMIN"))):
    try:
        job = retry_ingestion(db, job_id, actor_user_id=_user.id)
        return {"job_id": job.id, "status": job.status}
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/jobs/{job_id}/cancel")
def cancel_document_ingestion(job_id: int, db: Session = Depends(get_db), _user: User = Depends(require_roles("ADMIN"))):
    try:
        job = cancel_ingestion(db, job_id, actor_user_id=_user.id)
        return {"job_id": job.id, "status": job.status}
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/jobs/{job_id}/process")
def process_document_job(job_id: int, db: Session = Depends(get_db), _user: User = Depends(require_roles("ADMIN"))):
    try:
        return process_policy_ingestion(db, job_id, actor_user_id=_user.id)
    except ValueError as exc:
        code = 409 if "claimed" in str(exc) or "available" in str(exc) else 422
        raise HTTPException(status_code=code, detail=str(exc)) from exc


@router.post("/{document_id}/versions/{version_id}/activate")
def activate_document_version(document_id: int, version_id: int, db: Session = Depends(get_db), _user: User = Depends(require_roles("ADMIN"))):
    try:
        document = activate_policy_version(db, document_id, version_id, actor_user_id=_user.id)
        return {"document_id": document.id, "active_version_id": document.active_version_id, "status": document.document_status}
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/{document_id}/archive")
def archive_document(document_id: int, db: Session = Depends(get_db), _user: User = Depends(require_roles("ADMIN"))):
    try:
        document = archive_policy_document(db, document_id, actor_user_id=_user.id)
        return {"document_id": document.id, "status": document.document_status, "archived_at": document.archived_at}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{document_id}/versions/{version_id}/restore")
def restore_document_for_review(
    document_id: int,
    version_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(require_roles("ADMIN")),
):
    """Restore a verified archived version as an inactive review candidate."""
    try:
        document = restore_archived_policy_for_review(
            db, document_id, version_id, actor_user_id=_user.id
        )
        version = db.query(DocumentVersion).filter(
            DocumentVersion.id == version_id,
            DocumentVersion.document_id == document_id,
        ).first()
        return {
            "document_id": document.id,
            "version_id": version_id,
            "status": document.document_status,
            "version_status": version.processing_status if version else None,
            "active_version_id": document.active_version_id,
            "requires_separate_activation": True,
        }
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail="Administrator access with confirmed MFA is required") from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/{document_id}", response_model=DocumentResponse)
def get_document(document_id: int, db: Session = Depends(get_db), _user: User = Depends(require_roles("ADMIN"))):
    document = db.get(Document, document_id)
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found")
    return document


@router.put("/{document_id}", response_model=DocumentResponse)
def update_document(document_id: int, payload: DocumentUpdate, db: Session = Depends(get_db), _user: User = Depends(require_roles("ADMIN"))):
    document = db.query(Document).filter(Document.id == document_id).with_for_update().first()
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found")
    if document.active_version_id is not None:
        raise HTTPException(status_code=409, detail="Active policy metadata is versioned; upload a replacement version")
    data = payload.model_dump(exclude_unset=True, exclude_none=True)
    for key, value in data.items():
        setattr(document, key, value)
    db.commit()
    db.refresh(document)
    return document


@router.patch("/{document_id}/metadata")
def update_document_metadata(document_id: int, payload: DocumentMetadataUpdate, db: Session = Depends(get_db), _user: User = Depends(require_roles("ADMIN"))):
    document = db.query(Document).filter(Document.id == document_id).with_for_update().first()
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found")
    if document.active_version_id is not None:
        raise HTTPException(status_code=409, detail="Active policy metadata is immutable; upload and process a replacement version")
    candidate = {
        "document_name": document.document_name,
        "document_type": document.document_type,
        "access_level": document.access_level,
        "issuing_authority": document.issuing_authority,
        "description": document.description,
        "source_url": document.source_url,
        "publication_date": document.publication_date,
        "effective_date": document.effective_date,
        "expiry_date": document.expiry_date,
        "version_label": "draft",
        "language": document.language,
        "authorized_roles": document.authorized_roles,
        **(document.applicability or {}),
    }
    candidate.update(payload.model_dump(exclude_unset=True))
    try:
        validated = KnowledgeMetadata.model_validate(candidate)
    except Exception as exc:
        raise HTTPException(status_code=422, detail="Document metadata is invalid") from exc
    document.issuing_authority = validated.issuing_authority
    document.description = validated.description
    document.source_url = str(validated.source_url) if validated.source_url else None
    document.publication_date = validated.publication_date
    document.effective_date = validated.effective_date
    document.expiry_date = validated.expiry_date
    document.language = validated.language
    document.authorized_roles = validated.authorized_roles
    document.applicability = validated.applicability_json()
    db.commit()
    db.refresh(document)
    return {"document_id": document.id, "metadata": validated.model_dump(mode="json"), "document_status": document.document_status}


@router.get("/{document_id}/download")
def download_document(document_id: int, db: Session = Depends(get_db), _user: User = Depends(require_roles("ADMIN"))):
    document = db.get(Document, document_id)
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found")
    version = db.get(DocumentVersion, document.active_version_id) if document.active_version_id else None
    stored_reference = version.storage_path if version else document.file_path
    filename = safe_original_filename(version.original_filename if version else Path(document.file_path).name)
    extension = Path(filename).suffix.lower()
    if extension not in DOCUMENT_MEDIA_TYPES:
        raise HTTPException(status_code=400, detail="Unsupported stored document format")
    try:
        content = read_document(
            stored_reference,
            expected_sha256=version.file_hash if version else document.sha256,
        )
    except DocumentStorageError as exc:
        # Do not expose provider, bucket, key, or SDK exception details.
        raise HTTPException(status_code=503, detail="Document storage is temporarily unavailable") from exc
    return Response(
        content=content,
        media_type=DOCUMENT_MEDIA_TYPES[extension],
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename, safe='')}"},
    )


@router.get("/{document_id}/chunks", response_model=list[DocumentChunkResponse])
def get_document_chunks(document_id: int, db: Session = Depends(get_db), _user: User = Depends(require_roles("ADMIN"))):
    if db.get(Document, document_id) is None:
        raise HTTPException(status_code=404, detail="Document not found")
    return db.query(DocumentChunk).filter(DocumentChunk.document_id == document_id).order_by(DocumentChunk.document_version_id, DocumentChunk.chunk_index, DocumentChunk.id).all()


@router.post("/{document_id}/process")
def process_latest_document_version(document_id: int, db: Session = Depends(get_db), _user: User = Depends(require_roles("ADMIN"))):
    version = db.query(DocumentVersion).filter_by(document_id=document_id).order_by(DocumentVersion.version_number.desc()).first()
    if version is None:
        raise HTTPException(status_code=404, detail="Document version not found")
    job = db.query(IngestionJob).filter_by(document_version_id=version.id).first()
    if job is None:
        raise HTTPException(status_code=409, detail="No ingestion job is associated with this version")
    return process_document_job(job.id, db, _user)


@router.delete("/{document_id}")
def delete_document(document_id: int, db: Session = Depends(get_db), _user: User = Depends(require_roles("ADMIN"))):
    # The endpoint is retained for API compatibility, but policy history and
    # citations are protected by using archival rather than destructive delete.
    return archive_document(document_id, db, _user)


@router.delete("/{document_id}/chunks")
def delete_document_chunks_endpoint(document_id: int, db: Session = Depends(get_db), _user: User = Depends(require_roles("ADMIN"))):
    document = db.query(Document).filter(Document.id == document_id).with_for_update().first()
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found")
    if document.active_version_id is not None:
        raise HTTPException(status_code=409, detail="Active policy chunks cannot be deleted; archive the policy first")
    if db.query(DocumentVersion.id).filter(DocumentVersion.document_id == document_id, DocumentVersion.activated_at.is_not(None)).first():
        raise HTTPException(status_code=409, detail="Previously active policy citations are retained; document chunks cannot be purged")
    deleted = db.query(DocumentChunk).filter(DocumentChunk.document_id == document_id).delete(synchronize_session=False)
    db.commit()
    return {"document_id": document_id, "deleted_chunks": deleted}
