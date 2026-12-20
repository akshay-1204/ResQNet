"""Transactional persistence helpers for complete versioned embedding spaces."""
from datetime import datetime, timezone
from contextlib import contextmanager

from sqlalchemy import func, text

from app.models.models import DocumentChunkEmbedding, DocumentEmbeddingSet
from app.services.embedding_service import EmbeddingProfile


def lock_embedding_profile(db) -> None:
    """Serialize provider selection with policy activation in PostgreSQL."""
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(:lock_key)"), {"lock_key": 0x52455351454D42})


@contextmanager
def hold_embedding_profile_lock(db):
    """Hold the shared profile lock across re-embedding's per-batch commits."""
    engine = db.get_bind()
    if engine.dialect.name != "postgresql":
        yield
        return
    connection = engine.connect()
    lock_key = 0x52455351454D42
    acquired = False
    try:
        connection.execute(text("SELECT pg_advisory_lock(:lock_key)"), {"lock_key": lock_key})
        acquired = True
        yield
    finally:
        try:
            if acquired:
                connection.execute(text("SELECT pg_advisory_unlock(:lock_key)"), {"lock_key": lock_key})
        finally:
            connection.close()


def get_or_create_set(db, version_id: int, profile: EmbeddingProfile, expected_chunks: int) -> DocumentEmbeddingSet:
    row = (db.query(DocumentEmbeddingSet)
        .filter_by(document_version_id=version_id, provider=profile.provider,
                   model=profile.model, dimensions=profile.dimensions)
        .with_for_update().first())
    if row is None:
        row = DocumentEmbeddingSet(
            document_version_id=version_id, provider=profile.provider, model=profile.model,
            dimensions=profile.dimensions, status="PROCESSING", expected_chunks=expected_chunks,
            embedded_chunks=0, is_legacy_backfill=False,
        )
        db.add(row)
        db.flush()
    elif row.expected_chunks != expected_chunks:
        # Never silently re-map a version's citations/chunk indices.
        raise ValueError("EMBEDDING_SET_CHUNK_COUNT_CHANGED")
    if row.status == "READY" and row.embedded_chunks == expected_chunks:
        actual = db.query(func.count(DocumentChunkEmbedding.id)).filter_by(embedding_set_id=row.id).scalar() or 0
        if actual == expected_chunks:
            return row
    row.status = "PROCESSING"
    row.failure_category = None
    row.updated_at = datetime.now(timezone.utc)
    db.flush()
    return row


def vector_for_chunk(db, embedding_set_id: int, chunk_id: int):
    return db.query(DocumentChunkEmbedding).filter_by(
        embedding_set_id=embedding_set_id, document_chunk_id=chunk_id,
    ).first()


def store_vector(db, embedding_set_id: int, chunk_id: int, dimensions: int, vector: list[float]) -> None:
    existing = vector_for_chunk(db, embedding_set_id, chunk_id)
    if existing is None:
        db.add(DocumentChunkEmbedding(
            embedding_set_id=embedding_set_id, document_chunk_id=chunk_id,
            dimensions=dimensions, embedding=vector,
        ))
    elif existing.dimensions != dimensions:
        raise ValueError("EMBEDDING_SPACE_DIMENSION_CONFLICT")


def mark_set_progress(db, embedding_set: DocumentEmbeddingSet) -> int:
    count = db.query(func.count(DocumentChunkEmbedding.id)).filter_by(embedding_set_id=embedding_set.id).scalar() or 0
    embedding_set.embedded_chunks = count
    embedding_set.updated_at = datetime.now(timezone.utc)
    return count


def complete_set(db, embedding_set: DocumentEmbeddingSet) -> None:
    count = mark_set_progress(db, embedding_set)
    if count != embedding_set.expected_chunks:
        raise ValueError("EMBEDDING_SET_INCOMPLETE")
    embedding_set.status = "READY"
    embedding_set.failure_category = None
    embedding_set.updated_at = datetime.now(timezone.utc)
