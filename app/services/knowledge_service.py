"""Persistent administrator-managed policy catalog and PostgreSQL ingestion jobs."""
from datetime import datetime, timezone
from hashlib import sha256
import hmac
import math
from pathlib import Path
from secrets import token_hex
import os

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.models import (AdminMFACredential, AuditLog, Document, DocumentChunk, DocumentChunkEmbedding, DocumentEmbeddingSet, DocumentVersion, IngestionJob, User)
from app.schemas.knowledge import KnowledgeMetadata
from app.services.document_security import safe_original_filename, validate_document_bytes
from app.services.document_storage import discard_local_document, read_document, store_document
from app.services.pdf_service import extract_text_from_pdf
from app.services.docx_service import extract_text_from_docx
from app.services.chunking_service import chunk_document_pages
from app.services.embedding_service import (EmbeddingProviderError, generate_document_embeddings, get_embedding_profile, validate_embedding)
from app.services.embedding_catalog import (complete_set, get_or_create_set, hold_embedding_profile_lock, lock_embedding_profile, mark_set_progress, store_vector, vector_for_chunk)


def _require_admin_actor(db: Session, user_id: int) -> User:
    """Service-layer RBAC backstop; routes additionally validate MFA session proof."""
    actor = db.query(User).filter(User.id == user_id, User.is_active.is_(True)).first()
    if actor is None or actor.role.upper() != "ADMIN":
        raise PermissionError("Administrator access is required")
    mfa = db.query(AdminMFACredential).filter(
        AdminMFACredential.user_id == actor.id,
        AdminMFACredential.confirmed_at.is_not(None),
    ).first()
    if mfa is None:
        raise PermissionError("Confirmed administrator MFA is required")
    return actor


def _metadata_fields(metadata: KnowledgeMetadata) -> tuple[dict, list[str]]:
    raw = metadata.model_dump(mode="json")
    raw.pop("document_name", None)
    raw.pop("document_type", None)
    raw.pop("access_level", None)
    roles = raw.pop("authorized_roles")
    for field in ("source_url", "publication_date", "effective_date", "expiry_date"):
        raw.pop(field, None)
    return raw, roles


def create_policy_document(
    db: Session,
    *,
    content: bytes,
    filename: str,
    content_type: str | None,
    metadata: KnowledgeMetadata,
    uploaded_by: int,
    actor_user_id: int | None = None,
    document_id: int | None = None,
    storage_root: Path | None = None,
) -> tuple[Document, DocumentVersion, IngestionJob]:
    _require_admin_actor(db, actor_user_id if actor_user_id is not None else uploaded_by)
    original_filename = safe_original_filename(filename)
    extension = Path(original_filename).suffix.lower()
    digest = sha256(content).hexdigest()
    if db.query(DocumentVersion.id).filter(DocumentVersion.file_hash == digest).first():
        raise ValueError("An identical document file has already been uploaded")

    storage_reference: str | None = None
    pending_reference = f"pending://{token_hex(16)}"
    applicability, authorized_roles = _metadata_fields(metadata)
    try:
        if document_id is None:
            document = Document(
                document_name=metadata.document_name,
                file_path=pending_reference,
                document_type=metadata.document_type,
                access_level=metadata.access_level,
                uploaded_by=uploaded_by,
                sha256=digest,
                issuing_authority=metadata.issuing_authority,
                description=metadata.description,
                source_url=str(metadata.source_url) if metadata.source_url else None,
                publication_date=metadata.publication_date,
                effective_date=metadata.effective_date,
                expiry_date=metadata.expiry_date,
                language=metadata.language,
                applicability=applicability,
                authorized_roles=authorized_roles,
                document_status="UPLOADED",
            )
            db.add(document)
            db.flush()
            version_number = 1
        else:
            document = db.query(Document).filter(Document.id == document_id).with_for_update().first()
            if document is None or document.archived_at is not None:
                raise ValueError("Document not found or archived")
            version_number = (db.query(DocumentVersion.version_number)
                .filter(DocumentVersion.document_id == document.id)
                .order_by(DocumentVersion.version_number.desc()).limit(1).scalar() or 0) + 1

        version_metadata = metadata.model_dump(mode="json")
        version = DocumentVersion(
            document_id=document.id,
            version_number=version_number,
            file_hash=digest,
            storage_path=pending_reference,
            original_filename=original_filename,
            uploaded_by=uploaded_by,
            metadata_json=version_metadata,
            processing_status="QUEUED",
        )
        db.add(version)
        db.flush()
        job = IngestionJob(
            document_version_id=version.id,
            status="PENDING",
            stage="QUEUED",
        )
        db.add(job)
        # Flush relational constraints and IDs before creating an external
        # object, reducing orphan uploads when a uniqueness/FK check fails.
        db.flush()
        storage_reference = store_document(
            content, original_filename, content_type, local_root=storage_root
        )
        version.storage_path = storage_reference
        if document.active_version_id is None:
            document.file_path = storage_reference
        db.commit()
        db.refresh(document)
        db.refresh(version)
        db.refresh(job)
        return document, version, job
    except IntegrityError as exc:
        db.rollback()
        discard_local_document(storage_reference or "")
        raise ValueError("An identical document file has already been uploaded") from exc
    except Exception:
        db.rollback()
        discard_local_document(storage_reference or "")
        raise


def _extract(filename: str, content: bytes) -> list[dict]:
    extension = Path(filename).suffix.lower()
    if extension == ".pdf":
        return extract_text_from_pdf(content)
    if extension == ".docx":
        return extract_text_from_docx(content)
    raise ValueError("UNSUPPORTED_DOCUMENT_TYPE")


def _safe_failure(exc: Exception) -> str:
    if isinstance(exc, EmbeddingProviderError):
        return exc.category
    message = str(exc)
    if "no extractable text" in message.lower() or "empty" in message.lower():
        return "NO_EXTRACTABLE_TEXT"
    if isinstance(exc, FileNotFoundError):
        return "SOURCE_FILE_MISSING"
    if isinstance(exc, TimeoutError):
        return "PROVIDER_TIMEOUT"
    if "dimension" in message.lower() or "embedding" in message.lower():
        return "EMBEDDING_VALIDATION_FAILED"
    return "INGESTION_FAILED"

def process_policy_ingestion(db: Session, job_id: int, *, actor_user_id: int, worker_id: str = "api-worker") -> dict:
    _require_admin_actor(db, actor_user_id)
    profile = None
    now = datetime.now(timezone.utc)
    try:
        lease_seconds = int(os.getenv("RESQNET_INGESTION_LEASE_SECONDS", "3600"))
    except ValueError:
        lease_seconds = 3600
    lease_seconds = max(60, min(86400, lease_seconds))
    stale_before = now.timestamp() - lease_seconds
    stale_job = db.query(IngestionJob).filter(
        IngestionJob.id == job_id,
        IngestionJob.status == "PROCESSING",
        IngestionJob.locked_at.is_not(None),
        func.extract("epoch", IngestionJob.locked_at) < stale_before,
    ).with_for_update(skip_locked=True).first()
    if stale_job:
        stale_job.status = "RETRY_PENDING"
        stale_job.stage = "QUEUED"
        stale_job.error_summary = "WORKER_LEASE_EXPIRED"
        stale_job.locked_by = None
        stale_job.locked_at = None
        db.commit()
    job = (db.query(IngestionJob).filter(IngestionJob.id == job_id)
        .with_for_update(skip_locked=True).first())
    if job is None:
        raise ValueError("Ingestion job not found or currently claimed")
    if job.status == "COMPLETED":
        version = db.get(DocumentVersion, job.document_version_id)
        return {"job_id": job.id, "status": "COMPLETED", "chunks": version.embedded_chunks if version else 0}
    if job.status not in {"PENDING", "QUEUED", "RETRY_PENDING"}:
        raise ValueError("Ingestion job is not available for processing")
    version = db.query(DocumentVersion).filter(DocumentVersion.id == job.document_version_id).with_for_update().first()
    document = db.query(Document).filter(Document.id == version.document_id).with_for_update().first() if version else None
    if version is None or document is None:
        raise ValueError("Ingestion source is missing")
    job.status = "PROCESSING"
    job.stage = "EXTRACTING"
    job.retry_count += 1
    job.locked_by = worker_id[:120]
    job.locked_at = now
    job.started_at = now
    version.processing_status = "PROCESSING"
    if document.active_version_id is None:
        document.document_status = "PROCESSING"
    db.commit()

    try:
        content = read_document(version.storage_path, expected_sha256=version.file_hash)
        pages = _extract(version.original_filename, content)
        if not pages:
            raise ValueError("NO_EXTRACTABLE_TEXT")
        chunks = chunk_document_pages(pages, chunk_size=1000, chunk_overlap=150)
        if not chunks:
            raise ValueError("NO_EXTRACTABLE_TEXT")

        job = db.query(IngestionJob).filter(IngestionJob.id == job_id).with_for_update().one()
        version = db.query(DocumentVersion).filter(DocumentVersion.id == job.document_version_id).with_for_update().one()
        job.stage = "EMBEDDING"
        job.total_pages = len(pages)
        job.extracted_pages = len(pages)
        job.total_chunks = len(chunks)
        version.total_pages = len(pages)
        version.extracted_pages = len(pages)
        version.total_chunks = len(chunks)
        db.commit()

        # The legacy DocumentChunk.embedding column is retained. New provider
        # vectors are stored in a versioned side table and retrieval only sees
        # an entire READY set. Partial chunks survive retries but stay hidden.
        expected = {item["chunk_index"]: item for item in chunks}
        created_count = 0
        profile = get_embedding_profile(db)
        embedding_set = get_or_create_set(db, version.id, profile, len(chunks))
        persisted = {
            row.chunk_index: row
            for row in db.query(DocumentChunk).filter(
                DocumentChunk.document_version_id == version.id
            ).all()
        }
        for index, row in persisted.items():
            item = expected.get(index)
            if item is None or row.chunk_content != item["chunk_content"]:
                raise ValueError("CHUNK_CONTENT_CHANGED_FOR_VERSION")

        for start in range(0, len(chunks), 20):
            missing = []
            for item in chunks[start:start + 20]:
                row = persisted.get(item["chunk_index"])
                sidecar = vector_for_chunk(db, embedding_set.id, row.id) if row is not None else None
                if sidecar is not None:
                    validate_embedding(list(sidecar.embedding), profile.dimensions)
                    continue
                # Safely reuse known legacy NVIDIA vectors when the selected
                # space is exactly the same. Never infer Gemini provenance.
                metadata = (row.chunk_metadata or {}) if row is not None else {}
                old_provider = metadata.get("embedding_provider")
                old_model = metadata.get("embedding_model")
                if (row is not None and profile.provider == "NVIDIA"
                        and old_model == profile.model and old_provider in {None, "NVIDIA"}):
                    try:
                        legacy = validate_embedding(list(row.embedding), profile.dimensions)
                        store_vector(db, embedding_set.id, row.id, profile.dimensions, legacy)
                        continue
                    except (TypeError, ValueError, EmbeddingProviderError):
                        pass
                missing.append(item)

            vectors = generate_document_embeddings(
                [item["chunk_content"] for item in missing], profile=profile
            ) if missing else []
            if len(vectors) != len(missing):
                raise ValueError("EMBEDDING_COUNT_MISMATCH")
            version = db.query(DocumentVersion).filter(DocumentVersion.id == job.document_version_id).with_for_update().one()
            for item, vector in zip(missing, vectors):
                row = persisted.get(item["chunk_index"])
                if row is None:
                    row = DocumentChunk(
                        document_id=version.document_id,
                        document_version_id=version.id,
                        chunk_content=item["chunk_content"],
                        embedding=vector,
                        page_number=item.get("page_number"),
                        chunk_index=item["chunk_index"],
                        section_heading=item.get("section_heading"),
                        chunk_metadata={
                            "embedding_provider": profile.provider,
                            "embedding_model": profile.model,
                            "embedding_dimensions": profile.dimensions,
                            "source_locator": item.get("source_locator"),
                            "language": (version.metadata_json or {}).get("language", "en"),
                        },
                    )
                    db.add(row)
                    db.flush()
                    persisted[item["chunk_index"]] = row
                store_vector(db, embedding_set.id, row.id, profile.dimensions, vector)
                created_count += 1
            embedded_count = mark_set_progress(db, embedding_set)
            version.embedded_chunks = embedded_count
            job = db.query(IngestionJob).filter(IngestionJob.id == job_id).with_for_update().one()
            job.stage = "EMBEDDING"
            job.embedded_chunks = embedded_count
            job.locked_at = datetime.now(timezone.utc)
            db.commit()

        persisted = db.query(DocumentChunk).filter(DocumentChunk.document_version_id == version.id).all()
        if len(persisted) != len(chunks):
            raise ValueError("PERSISTED_CHUNK_SET_INCOMPLETE")
        complete_set(db, embedding_set)

        version = db.query(DocumentVersion).filter(DocumentVersion.id == job.document_version_id).with_for_update().one()
        version.embedded_chunks = embedding_set.embedded_chunks
        version.processing_status = "COMPLETED"
        job = db.query(IngestionJob).filter(IngestionJob.id == job_id).with_for_update().one()
        job.status = "COMPLETED"
        job.stage = "COMPLETED"
        job.embedded_chunks = len(persisted)
        job.completed_at = datetime.now(timezone.utc)
        job.locked_by = None
        job.locked_at = None
        document = db.query(Document).filter(Document.id == version.document_id).with_for_update().one()
        document.document_status = "READY" if document.active_version_id else "UPLOADED"
        db.commit()
        return {"job_id": job_id, "status": "COMPLETED", "pages": len(pages), "chunks_created": created_count, "embedding_dimension": 2048}
    except Exception as exc:
        db.rollback()
        job = db.query(IngestionJob).filter(IngestionJob.id == job_id).with_for_update().first()
        if job:
            failed_set = (db.query(DocumentEmbeddingSet).filter_by(
                document_version_id=job.document_version_id,
                provider=profile.provider,
                model=profile.model,
                dimensions=profile.dimensions,
            ).with_for_update().first()) if profile is not None else None
            if failed_set:
                failed_set.status = "FAILED"
                failed_set.failure_category = _safe_failure(exc)[:48]
            version = db.query(DocumentVersion).filter(
                DocumentVersion.id == job.document_version_id
            ).with_for_update().first()
            document = db.query(Document).filter(
                Document.id == version.document_id
            ).with_for_update().first() if version else None
            job.status = "FAILED"
            job.stage = "FAILED"
            job.error_summary = _safe_failure(exc)
            job.completed_at = datetime.now(timezone.utc)
            job.locked_by = None
            job.locked_at = None
            if version:
                version.processing_status = "FAILED"
                if document and document.active_version_id is None:
                    document.document_status = "FAILED"
            db.commit()
        raise ValueError(_safe_failure(exc)) from None

def retry_ingestion(db: Session, job_id: int, *, actor_user_id: int) -> IngestionJob:
    _require_admin_actor(db, actor_user_id)
    job = db.query(IngestionJob).filter(IngestionJob.id == job_id).with_for_update().first()
    if job is None:
        raise ValueError("Ingestion job not found")
    if job.status != "FAILED":
        raise ValueError("Only failed ingestion jobs can be retried")
    version = db.query(DocumentVersion).filter(DocumentVersion.id == job.document_version_id).with_for_update().one()
    job.status = "RETRY_PENDING"
    job.stage = "QUEUED"
    job.error_summary = None
    job.started_at = None
    job.completed_at = None
    version.processing_status = "QUEUED"
    db.commit()
    db.refresh(job)
    return job


def reembed_document_version(db: Session, document_id: int, version_id: int, *, actor_user_id: int, target_profile=None) -> dict:
    with hold_embedding_profile_lock(db):
        return _reembed_document_version_locked(
            db, document_id, version_id, actor_user_id=actor_user_id, target_profile=target_profile
        )


def _reembed_document_version_locked(db: Session, document_id: int, version_id: int, *, actor_user_id: int, target_profile=None) -> dict:
    """Create/resume one complete provider-specific set without changing citations."""
    actor = _require_admin_actor(db, actor_user_id)
    version = (db.query(DocumentVersion).filter_by(id=version_id, document_id=document_id)
        .with_for_update().first())
    if version is None or version.processing_status != "COMPLETED":
        raise ValueError("Only a fully processed document version can be re-embedded")
    chunks = (db.query(DocumentChunk).filter_by(document_version_id=version.id)
        .order_by(DocumentChunk.chunk_index).all())
    if not chunks or len(chunks) != version.total_chunks or version.embedded_chunks != version.total_chunks:
        raise ValueError("Document version does not have a complete chunk set")
    profile = target_profile or get_embedding_profile(db)
    embedding_set = get_or_create_set(db, version.id, profile, len(chunks))
    try:
        for start in range(0, len(chunks), 20):
            batch = chunks[start:start + 20]
            missing = []
            for chunk in batch:
                stored = vector_for_chunk(db, embedding_set.id, chunk.id)
                if stored is not None:
                    validate_embedding(list(stored.embedding), profile.dimensions)
                    continue
                metadata = chunk.chunk_metadata or {}
                if (profile.provider == "NVIDIA" and metadata.get("embedding_model") == profile.model
                        and metadata.get("embedding_provider") in {None, "NVIDIA"}):
                    try:
                        legacy = validate_embedding(list(chunk.embedding), profile.dimensions)
                        store_vector(db, embedding_set.id, chunk.id, profile.dimensions, legacy)
                        continue
                    except (TypeError, ValueError, EmbeddingProviderError):
                        pass
                missing.append(chunk)
            vectors = generate_document_embeddings(
                [chunk.chunk_content for chunk in missing], profile=profile
            ) if missing else []
            if len(vectors) != len(missing):
                raise ValueError("EMBEDDING_COUNT_MISMATCH")
            for chunk, vector in zip(missing, vectors):
                store_vector(db, embedding_set.id, chunk.id, profile.dimensions, vector)
            mark_set_progress(db, embedding_set)
            db.commit()

        complete_set(db, embedding_set)
        db.add(AuditLog(
            user_id=actor.id, action="DOCUMENT_VERSION_REEMBEDDED",
            entity_type="DOCUMENT_VERSION", entity_id=version.id,
            description=(f"Complete {profile.provider} embedding set for model {profile.model} "
                         f"at {profile.dimensions} dimensions was verified; original and citations retained."),
        ))
        db.commit()
        return {"document_id": document_id, "version_id": version.id,
                "provider": profile.provider, "model": profile.model,
                "dimensions": profile.dimensions, "status": "READY",
                "embedded_chunks": embedding_set.embedded_chunks}
    except Exception as exc:
        db.rollback()
        failed = (db.query(DocumentEmbeddingSet).filter_by(
            document_version_id=version_id, provider=profile.provider,
            model=profile.model, dimensions=profile.dimensions,
        ).with_for_update().first())
        if failed:
            failed.status = "FAILED"
            failed.failure_category = _safe_failure(exc)[:48]
            failed.updated_at = datetime.now(timezone.utc)
            db.commit()
        raise ValueError(_safe_failure(exc)) from None


def cancel_ingestion(db: Session, job_id: int, *, actor_user_id: int) -> IngestionJob:
    _require_admin_actor(db, actor_user_id)
    job = db.query(IngestionJob).filter(IngestionJob.id == job_id).with_for_update().first()
    if job is None:
        raise ValueError("Ingestion job not found")
    if job.status not in {"PENDING", "QUEUED", "RETRY_PENDING"}:
        raise ValueError("Only queued ingestion jobs can be cancelled")
    version = db.query(DocumentVersion).filter(DocumentVersion.id == job.document_version_id).with_for_update().one()
    job.status = "CANCELLED"
    job.stage = "CANCELLED"
    job.completed_at = datetime.now(timezone.utc)
    job.error_summary = None
    version.processing_status = "FAILED"
    db.commit()
    db.refresh(job)
    return job


def activate_policy_version(db: Session, document_id: int, version_id: int, *, actor_user_id: int) -> Document:
    _require_admin_actor(db, actor_user_id)
    lock_embedding_profile(db)
    document = db.query(Document).filter(Document.id == document_id).with_for_update().first()
    version = db.query(DocumentVersion).filter(
        DocumentVersion.id == version_id,
        DocumentVersion.document_id == document_id,
    ).with_for_update().first()
    if document is None or version is None:
        raise ValueError("Document version not found")
    if version.processing_status != "COMPLETED" or version.embedded_chunks < 1:
        raise ValueError("Only fully processed versions with embeddings can be activated")
    profile = get_embedding_profile(db)
    selected_set = (db.query(DocumentEmbeddingSet).filter_by(
        document_version_id=version.id, provider=profile.provider, model=profile.model,
        dimensions=profile.dimensions, status="READY",
    ).with_for_update().first())
    if selected_set is None or selected_set.embedded_chunks != selected_set.expected_chunks:
        raise ValueError("A complete embedding set for the selected provider is required before activation")
    actual_count = db.query(func.count(DocumentChunkEmbedding.id)).filter_by(
        embedding_set_id=selected_set.id
    ).scalar() or 0
    if actual_count != selected_set.expected_chunks:
        raise ValueError("The selected embedding set is incomplete")
    metadata = version.metadata_json or {}
    if not metadata.get("issuing_authority") or not metadata.get("category"):
        raise ValueError("Issuing authority and policy category are required before activation")
    now = datetime.now(timezone.utc)
    effective = metadata.get("effective_date")
    expiry = metadata.get("expiry_date")
    if effective and datetime.fromisoformat(effective.replace("Z", "+00:00")) > now:
        raise ValueError("Policy effective date is in the future")
    if expiry and datetime.fromisoformat(expiry.replace("Z", "+00:00")) <= now:
        raise ValueError("Expired policy versions cannot be activated")
    if document.active_version_id and document.active_version_id != version.id:
        previous = db.query(DocumentVersion).filter(DocumentVersion.id == document.active_version_id).with_for_update().first()
        if previous:
            previous.is_active = False
            previous.processing_status = "ARCHIVED"
    version.is_active = True
    version.activated_at = now
    document.active_version_id = version.id
    document.document_status = "READY"
    document.archived_at = None
    document.file_path = version.storage_path
    document.sha256 = version.file_hash
    document.document_name = metadata.get("document_name", document.document_name)
    document.document_type = metadata.get("document_type", document.document_type)
    document.access_level = metadata.get("access_level", document.access_level)
    document.issuing_authority = metadata.get("issuing_authority")
    document.description = metadata.get("description")
    document.source_url = metadata.get("source_url")
    document.publication_date = datetime.fromisoformat(metadata["publication_date"].replace("Z", "+00:00")) if metadata.get("publication_date") else None
    document.effective_date = datetime.fromisoformat(metadata["effective_date"].replace("Z", "+00:00")) if metadata.get("effective_date") else None
    document.expiry_date = datetime.fromisoformat(metadata["expiry_date"].replace("Z", "+00:00")) if metadata.get("expiry_date") else None
    document.language = metadata.get("language", "en")
    document.applicability = {key: metadata[key] for key in ("category", "disaster_types", "scope_level", "state", "district", "locality") if key in metadata}
    document.authorized_roles = metadata.get("authorized_roles", ["CITIZEN", "VOLUNTEER", "NGO", "ADMIN"])
    db.commit()
    db.refresh(document)
    return document


def archive_policy_document(db: Session, document_id: int, *, actor_user_id: int) -> Document:
    _require_admin_actor(db, actor_user_id)
    document = db.query(Document).filter(Document.id == document_id).with_for_update().first()
    if document is None:
        raise ValueError("Document not found")
    if document.active_version_id:
        version = db.query(DocumentVersion).filter(DocumentVersion.id == document.active_version_id).with_for_update().first()
        if version:
            version.is_active = False
            version.processing_status = "ARCHIVED"
    document.active_version_id = None
    document.archived_at = datetime.now(timezone.utc)
    document.document_status = "ARCHIVED"
    db.commit()
    db.refresh(document)
    return document


def restore_archived_policy_for_review(
    db: Session, document_id: int, version_id: int, *, actor_user_id: int
) -> Document:
    """Restore one archived latest version to inactive review without re-embedding."""
    actor = _require_admin_actor(db, actor_user_id)
    document = db.query(Document).filter(Document.id == document_id).with_for_update().first()
    if document is None:
        raise ValueError("Document not found")
    version = db.query(DocumentVersion).filter(
        DocumentVersion.id == version_id,
        DocumentVersion.document_id == document_id,
    ).with_for_update().first()
    if version is None:
        raise ValueError("Document version not found")
    if (document.document_status != "ARCHIVED" or document.archived_at is None
            or document.active_version_id is not None or version.is_active
            or version.processing_status != "ARCHIVED"):
        raise ValueError("Only an archived inactive version can be restored for review")
    latest_version_number = (db.query(func.max(DocumentVersion.version_number))
        .filter(DocumentVersion.document_id == document_id).scalar())
    if version.version_number != latest_version_number:
        raise ValueError("Only the latest archived version can be restored for review")

    try:
        content = read_document(version.storage_path, expected_sha256=version.file_hash)
        if not hmac.compare_digest(sha256(content).hexdigest(), version.file_hash):
            raise ValueError("Original checksum validation failed")
        validate_document_bytes(content, Path(version.original_filename).suffix.lower())
    except Exception:
        db.rollback()
        raise ValueError("Archived original file could not be verified") from None

    sets = db.query(DocumentEmbeddingSet).filter_by(
        document_version_id=version.id, status="READY",
    ).all()
    if not sets:
        db.rollback()
        raise ValueError("Archived version has no verified complete embedding set")
    verified = False
    for embedding_set in sets:
        actual = db.query(func.count(DocumentChunkEmbedding.id)).filter_by(embedding_set_id=embedding_set.id).scalar() or 0
        if (embedding_set.expected_chunks == version.total_chunks
                and embedding_set.embedded_chunks == version.total_chunks and actual == version.total_chunks):
            verified = True
            break
    if not verified:
        db.rollback()
        raise ValueError("Archived version embedding set is incomplete")

    # Restore the existing processed version for review only. Keep its file,
    # version metadata, chunks, vectors, and history; activation is separate.
    version.processing_status = "COMPLETED"
    document.document_status = "UPLOADED"
    document.archived_at = None
    db.add(AuditLog(
        user_id=actor.id,
        action="DOCUMENT_RESTORED_TO_REVIEW",
        entity_type="DOCUMENT",
        entity_id=document.id,
        description=(
            f"Archived document version {version.version_number} restored to inactive review "
            "after original checksum and stored embeddings were verified; vectors reused."
        ),
    ))
    db.commit()
    db.refresh(document)
    db.refresh(version)
    return document

def authorized_document_stats(db: Session, *, actor_user_id: int) -> dict:
    _require_admin_actor(db, actor_user_id)
    from sqlalchemy import func, case
    docs = db.query(
        func.count(Document.id),
        func.count(case((Document.active_version_id.is_not(None), 1))),
        func.count(case((Document.document_status == "ARCHIVED", 1))),
        func.count(case((Document.document_status == "FAILED", 1))),
    ).one()
    return {
        "total_documents": docs[0],
        "active_documents": docs[1],
        "archived_documents": docs[2],
        "failed_documents": docs[3],
        "document_versions": db.query(func.count(DocumentVersion.id)).scalar() or 0,
        "total_chunks": db.query(func.count(DocumentChunk.id)).scalar() or 0,
        "embedded_chunks": db.query(func.count(DocumentChunk.id)).filter(DocumentChunk.embedding.is_not(None)).scalar() or 0,
        "embedding_dimensions": 2048,
        "pending_ingestion_jobs": db.query(func.count(IngestionJob.id)).filter(IngestionJob.status.in_(["PENDING", "QUEUED", "RETRY_PENDING", "PROCESSING"])).scalar() or 0,
        "failed_ingestion_jobs": db.query(func.count(IngestionJob.id)).filter(IngestionJob.status == "FAILED").scalar() or 0,
        "documents_by_category": db.query(Document.applicability["category"].astext, func.count(Document.id)).group_by(Document.applicability["category"].astext).all(),
        "documents_by_scope": db.query(Document.applicability["scope_level"].astext, func.count(Document.id)).group_by(Document.applicability["scope_level"].astext).all(),
    }
