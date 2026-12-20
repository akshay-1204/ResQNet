import math
from numbers import Real
import requests
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception

from app.core.nvidia_client import get_nvidia_embeddings

EMBEDDING_DIMENSION = 2048


def _is_transient_provider_error(exc: BaseException) -> bool:
    # Do not replay permanent HTTP 4xx/configuration errors. The NVIDIA
    # integration exposes network failures as requests exceptions and its
    # asynchronous inference polling timeout as built-in TimeoutError.
    return isinstance(exc, (requests.ConnectionError, requests.Timeout, TimeoutError))


@retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=0.5, min=0.5, max=4),
    retry=retry_if_exception(_is_transient_provider_error),
    reraise=True,
)
def _embed_documents(client, texts: list[str]):
    return client.embed_documents(texts)


@retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=0.5, min=0.5, max=4),
    retry=retry_if_exception(_is_transient_provider_error),
    reraise=True,
)
def _embed_query(client, query: str):
    return client.embed_query(query)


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

    vectors = _embed_documents(embeddings_client, texts)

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

    vector = _embed_query(embeddings_client, query)

    return validate_embedding(vector)
