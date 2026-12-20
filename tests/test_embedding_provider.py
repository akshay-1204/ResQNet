import pytest
import requests

from app.services.embedding_service import (
    EMBEDDING_DIMENSION,
    EmbeddingProfile,
    EmbeddingProviderError,
    _classify_status,
    _gemini_embed,
    generate_document_embeddings,
    generate_query_embedding,
    provider_health,
    validate_embedding,
)
from app.services.embedding_catalog import hold_embedding_profile_lock, lock_embedding_profile


def _vector(size=EMBEDDING_DIMENSION):
    return [0.25] + [0.0] * (size - 1)


def test_gemini_documents_and_queries_use_matching_2048_profile(monkeypatch):
    calls = []

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"embeddings": [{"values": _vector()} for _ in calls[-1]["json"]["requests"]]}

    def fake_post(url, **kwargs):
        calls.append({"url": url, **kwargs})
        return Response()

    monkeypatch.setenv("GEMINI_API_KEY", "test-only-key")
    monkeypatch.setattr("app.services.embedding_service.requests.post", fake_post)
    profile = EmbeddingProfile("GEMINI", "gemini-embedding-001", 2048)
    assert len(generate_document_embeddings(["synthetic policy"], profile=profile)[0]) == 2048
    assert len(generate_query_embedding("synthetic query", profile=profile)) == 2048
    assert calls[0]["json"]["requests"][0]["embedContentConfig"]["taskType"] == "RETRIEVAL_DOCUMENT"
    assert calls[1]["json"]["requests"][0]["embedContentConfig"]["taskType"] == "RETRIEVAL_QUERY"
    assert calls[0]["json"]["requests"][0]["embedContentConfig"]["outputDimensionality"] == 2048
    assert all("synthetic" in str(call["json"]) for call in calls)


@pytest.mark.parametrize("status,body,expected", [
    (401, "", "AUTHENTICATION_FAILED"),
    (429, "", "RATE_LIMITED"),
    (410, "", "MODEL_RETIRED"),
    (400, "endpoint is DEGRADED", "PROVIDER_DEGRADED"),
    (400, "bad payload", "INVALID_PROVIDER_REQUEST"),
    (503, "", "PROVIDER_UNAVAILABLE"),
])
def test_safe_provider_error_classification(status, body, expected):
    assert _classify_status(status, body) == expected


def test_invalid_dimensions_are_rejected():
    with pytest.raises(EmbeddingProviderError) as error:
        validate_embedding(_vector(768))
    assert error.value.category == "INVALID_EMBEDDING_DIMENSIONS"


def test_missing_provider_key_is_degraded_without_probe(monkeypatch):
    monkeypatch.setenv("RESQNET_EMBEDDING_PROVIDER", "GEMINI")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    result = provider_health(probe=False)
    assert result["status"] == "DEGRADED"
    assert result["category"] == "CREDENTIALS_MISSING"
    assert result["probe_performed"] is False


def test_nvidia_remains_the_default_compatible_provider(monkeypatch):
    class FakeNvidia:
        def embed_documents(self, texts):
            return [_vector() for _ in texts]

        def embed_query(self, text):
            return _vector()

    monkeypatch.delenv("RESQNET_EMBEDDING_PROVIDER", raising=False)
    monkeypatch.setenv("NVIDIA_API_KEY", "test-only-key")
    monkeypatch.setattr("app.core.nvidia_client.get_nvidia_embeddings", lambda model=None: FakeNvidia())
    profile = EmbeddingProfile("NVIDIA", "nvidia/nemotron-3.5-embed-1b", 2048)
    assert len(generate_document_embeddings(["synthetic"], profile=profile)[0]) == 2048
    assert len(generate_query_embedding("synthetic", profile=profile)) == 2048


def test_provider_http_error_is_sanitized_and_not_retried(monkeypatch):
    calls = 0

    class Response:
        status_code = 410
        text = "retired provider model; synthetic response"

    def fake_post(*args, **kwargs):
        nonlocal calls
        calls += 1
        error = requests.HTTPError(response=Response())
        raise error

    monkeypatch.setenv("GEMINI_API_KEY", "test-only-key")
    monkeypatch.setattr("app.services.embedding_service.requests.post", fake_post)
    with pytest.raises(EmbeddingProviderError) as error:
        _gemini_embed(["synthetic"], EmbeddingProfile("GEMINI", "gemini-embedding-001"), "RETRIEVAL_QUERY")
    assert error.value.category == "MODEL_RETIRED"
    assert calls == 1


def test_gemini_rate_limit_retries_and_recovers(monkeypatch):
    calls = 0

    class Response:
        status_code = 429
        text = "synthetic rate limit"

        def raise_for_status(self):
            raise requests.HTTPError(response=self)

    class Success:
        def raise_for_status(self):
            pass

        def json(self):
            return {"embeddings": [{"values": _vector()}]}

    def fake_post(*args, **kwargs):
        nonlocal calls
        calls += 1
        return Response() if calls == 1 else Success()

    monkeypatch.setenv("GEMINI_API_KEY", "test-only-key")
    monkeypatch.setattr("app.services.embedding_service.requests.post", fake_post)
    vectors = _gemini_embed(["synthetic"], EmbeddingProfile("GEMINI", "gemini-embedding-001"), "RETRIEVAL_QUERY")
    assert len(vectors[0]) == 2048
    assert calls == 2


@pytest.mark.parametrize("dialect", ["postgresql", "sqlite"])
def test_embedding_profile_lock_is_shared_only_on_postgresql(dialect):
    class Bind:
        class Dialect:
            name = dialect
        dialect = Dialect()

    class Session:
        def __init__(self):
            self.calls = []

        def get_bind(self):
            return Bind()

        def execute(self, statement, parameters):
            self.calls.append((str(statement), parameters))

    session = Session()
    lock_embedding_profile(session)
    if dialect == "postgresql":
        assert len(session.calls) == 1
        assert "pg_advisory_xact_lock" in session.calls[0][0]
    else:
        assert session.calls == []


def test_reembedding_profile_lock_is_held_until_all_batches_finish():
    events = []

    class Connection:
        def execute(self, statement, parameters):
            events.append("lock" if "pg_advisory_lock(" in str(statement) else "unlock")

        def close(self):
            events.append("close")

    class Engine:
        class Dialect:
            name = "postgresql"
        dialect = Dialect()

        def connect(self):
            return Connection()

    class Session:
        def get_bind(self):
            return Engine()

    with hold_embedding_profile_lock(Session()):
        events.append("batch")
    assert events == ["lock", "batch", "unlock", "close"]
