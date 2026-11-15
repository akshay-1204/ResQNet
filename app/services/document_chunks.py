
import math
from typing import Any

from sqlalchemy.orm import Session

from app.models.models import Document, DocumentChunk


EMBEDDING_DIMENSION = 2048


def validate_chunks(chunks: list[dict[str, Any]]) -> None:
    """
    Validate document chunks before storing them.
    """

    if not chunks:
        raise ValueError("At least one chunk is required")

    for chunk in chunks:
        if not isinstance(chunk, dict):
            raise ValueError("Every chunk must be a dictionary")

        content = chunk.get("chunk_content")

        if not isinstance(content, str) or not content.strip():
            raise ValueError(
                "Every chunk must have valid content"
            )

        page_number = chunk.get("page_number")

        if page_number is not None:
            if (
                not isinstance(page_number, int)
                or isinstance(page_number, bool)
                or page_number < 1
            ):
                raise ValueError(
                    "Page number must be a positive integer"
                )

        embedding = chunk.get("embedding")

        if (
            not isinstance(embedding, list)
            or len(embedding) != EMBEDDING_DIMENSION
        ):
            raise ValueError(
                f"Every chunk must contain a "
                f"{EMBEDDING_DIMENSION}-dimensional embedding"
            )

        if any(
            not isinstance(value, (int, float))
            or isinstance(value, bool)
            or not math.isfinite(value)
            for value in embedding
        ):
            raise ValueError(
                "Embedding values must be finite numbers"
            )

        metadata = chunk.get("chunk_metadata")

        if metadata is not None and not isinstance(metadata, dict):
            raise ValueError(
                "Chunk metadata must be a dictionary"
            )


def create_document_chunks(
    db: Session,
    document_id: int,
    chunks: list[dict[str, Any]]
) -> list[DocumentChunk]:
    """
    Store document chunks with NVIDIA embeddings.

    The caller is responsible for committing the transaction.
    """

    document = db.query(Document).filter(
        Document.id == document_id
    ).first()

    if not document:
        raise ValueError("Document not found")

    validate_chunks(chunks)

    document_chunks = []

    for chunk in chunks:
        document_chunk = DocumentChunk(
            document_id=document.id,
            organization_id=document.organization_id,
            chunk_content=chunk["chunk_content"],
            embedding=chunk["embedding"],
            page_number=chunk.get("page_number"),
            chunk_metadata=chunk.get("chunk_metadata")
        )

        document_chunks.append(document_chunk)

    db.add_all(document_chunks)
    db.flush()

    return document_chunks


def replace_document_chunks(
    db: Session,
    document_id: int,
    chunks: list[dict[str, Any]]
) -> list[DocumentChunk]:
    """
    Replace existing document chunks with new chunks
    and their NVIDIA embeddings.

    The caller is responsible for committing or rolling back.
    """

    document = db.query(Document).filter(
        Document.id == document_id
    ).first()

    if not document:
        raise ValueError("Document not found")

    # Validate all replacement chunks before deleting old ones.
    validate_chunks(chunks)

    db.query(DocumentChunk).filter(
        DocumentChunk.document_id == document_id
    ).delete(synchronize_session=False)

    return create_document_chunks(
        db=db,
        document_id=document_id,
        chunks=chunks
    )


def delete_document_chunks(
    db: Session,
    document_id: int
) -> int:
    """
    Delete all chunks belonging to a document.

    The caller is responsible for committing the transaction.
    """

    document = db.query(Document).filter(
        Document.id == document_id
    ).first()

    if not document:
        raise ValueError("Document not found")

    deleted_count = db.query(DocumentChunk).filter(
        DocumentChunk.document_id == document_id
    ).delete(synchronize_session=False)

    db.flush()

    return deleted_count
