import math
from numbers import Real

from app.core.nvidia_client import get_nvidia_embeddings

EMBEDDING_DIMENSION = 2048


def validate_embedding(vector: list[float]) -> list[float]:
    """Reject malformed vectors before they reach pgvector or search."""
    if not isinstance(vector, (list, tuple)):
        raise ValueError("Embedding must be a numeric sequence")

    if len(vector) != EMBEDDING_DIMENSION:
        raise ValueError(
            f"Expected {EMBEDDING_DIMENSION} dimensions, "
            f"but received {len(vector)}"
        )

    if any(
        isinstance(value, bool)
        or not isinstance(value, Real)
        or not math.isfinite(value)
        for value in vector
    ):
        raise ValueError("Embedding values must be finite numbers")

    if not any(vector):
        raise ValueError("Embedding must not be a zero vector")

    return list(vector)


def generate_document_embeddings(
    texts: list[str]
) -> list[list[float]]:

    if not texts:
        raise ValueError("At least one text chunk is required")

    if any(
        not isinstance(text, str) or not text.strip()
        for text in texts
    ):
        raise ValueError("All text chunks must contain valid text")

    embeddings_client = get_nvidia_embeddings()

    vectors = embeddings_client.embed_documents(texts)

    if len(vectors) != len(texts):
        raise ValueError(
            "Number of embeddings does not match number of chunks"
        )

    return [
        validate_embedding(vector)
        for vector in vectors
    ]


def generate_query_embedding(
    query: str
) -> list[float]:

    if not isinstance(query, str) or not query.strip():
        raise ValueError("Search query cannot be empty")

    embeddings_client = get_nvidia_embeddings()

    vector = embeddings_client.embed_query(query)

    return validate_embedding(vector)
