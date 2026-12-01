
import math

from sqlalchemy.orm import Session

from app.models.models import (
    Document,
    DocumentChunk,
    User
)

from app.services.embedding_service import (
    generate_query_embedding
)
from app.core.nvidia_client import NVIDIA_MODEL


def retrieve_relevant_chunks(
    db: Session,
    query: str,
    current_user: User,
    top_k: int = 5,
    organization_id: int | None = None,
    document_id: int | None = None
) -> list[dict]:
    """
    Retrieve relevant document chunks using pgvector.

    Enforces the existing ResQNet document policy:
    - ADMIN and RELIEF_COORDINATOR: all documents
    - Other authenticated users: own documents only
    """

    if current_user is None:
        raise PermissionError(
            "Authentication is required for document retrieval"
        )

    if not current_user.is_active:
        raise PermissionError(
            "Inactive users cannot retrieve documents"
        )

    if not isinstance(query, str) or not query.strip():
        raise ValueError("Search query cannot be empty")

    if (
        not isinstance(top_k, int)
        or isinstance(top_k, bool)
        or not 1 <= top_k <= 20
    ):
        raise ValueError("top_k must be between 1 and 20")

    if organization_id is not None and (
        isinstance(organization_id, bool)
        or not isinstance(organization_id, int)
        or organization_id < 1
    ):
        raise ValueError("Invalid organization_id")

    if document_id is not None and (
        isinstance(document_id, bool)
        or not isinstance(document_id, int)
        or document_id < 1
    ):
        raise ValueError("Invalid document_id")

    role = (current_user.role or "").upper()

    privileged_roles = {
        "ADMIN",
        "RELIEF_COORDINATOR"
    }

    # Apply authorization before retrieving document content.
    authorized_documents = db.query(Document.id)

    if role not in privileged_roles:
        authorized_documents = authorized_documents.filter(
            Document.uploaded_by == current_user.id
        )

    if organization_id is not None:
        authorized_documents = authorized_documents.filter(
            Document.organization_id == organization_id
        )

    if document_id is not None:
        authorized_documents = authorized_documents.filter(
            Document.id == document_id
        )

    # Check whether the requested document is accessible.
    if document_id is not None:
        accessible_document = authorized_documents.first()

        if accessible_document is None:
            raise PermissionError(
                "Document not found or access denied"
            )

    query_embedding = generate_query_embedding(
        query.strip()
    )

    cosine_distance = (
        DocumentChunk.embedding.cosine_distance(
            query_embedding
        )
    )

    search_query = (
        db.query(
            DocumentChunk,
            Document.document_name,
            cosine_distance.label("distance")
        )
        .join(
            Document,
            DocumentChunk.document_id == Document.id
        )
        .filter(
            Document.id.in_(authorized_documents),
            DocumentChunk.chunk_metadata["embedding_model"].astext == NVIDIA_MODEL,
        )
    )

    if document_id is not None:
        search_query = search_query.filter(
            DocumentChunk.document_id == document_id
        )

    results = (
        search_query
        .order_by(cosine_distance.asc())
        .limit(top_k)
        .all()
    )

    retrieved_chunks = []

    for chunk, document_name, distance in results:
        if distance is None or not math.isfinite(distance):
            continue

        retrieved_chunks.append({
            "chunk_id": chunk.id,
            "document_id": chunk.document_id,
            "document_name": document_name,
            "organization_id": chunk.organization_id,
            "page_number": chunk.page_number,
            "chunk_content": chunk.chunk_content,
            "chunk_metadata": chunk.chunk_metadata,
            "similarity_score": 1.0 - float(distance)
        })

    return retrieved_chunks
