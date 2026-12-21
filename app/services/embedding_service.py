"""Central embedding provider selection, validation, and safe diagnostics."""
from __future__ import annotations

from dataclasses import dataclass
import math
import os
import re
import time
from numbers import Real
from typing import Any

import requests
from tenacity import Retrying, retry_if_exception, stop_after_attempt, wait_exponential

EMBEDDING_DIMENSION = 2048
GEMINI_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models"
DEFAULT_NVIDIA_MODEL = "nvidia/nemotron-3.5-embed-1b"
DEFAULT_GEMINI_MODEL = "gemini-embedding-001"
_SAFE_CATEGORIES = {
    "CREDENTIALS_MISSING", "AUTHENTICATION_FAILED", "RATE_LIMITED",
    "PROVIDER_DEGRADED", "MODEL_RETIRED", "INVALID_PROVIDER_REQUEST",
    "INVALID_EMBEDDING_DIMENSIONS", "PROVIDER_TIMEOUT", "PROVIDER_UNAVAILABLE",
    "PROVIDER_FAILURE", "CONFIGURATION_INVALID", "SETTINGS_UNAVAILABLE",
}


@dataclass(frozen=True)
class EmbeddingProfile:
    provider: str
    model: str
    dimensions: int = EMBEDDING_DIMENSION

    @property
    def space_key(self) -> str:
        return f"{self.provider}:{self.model}:{self.dimensions}"


class EmbeddingProviderError(ValueError):
    def __init__(
        self,
        category: str,
        safe_message: str | None = None,
        *,
        expected_dimensions: int | None = None,
        actual_dimensions: int | None = None,
    ):
        self.category = category if category in _SAFE_CATEGORIES else "PROVIDER_FAILURE"
        self.expected_dimensions = expected_dimensions
        self.actual_dimensions = actual_dimensions
        super().__init__(safe_message or self.category)


def _env_profile() -> EmbeddingProfile:
    provider = os.getenv("RESQNET_EMBEDDING_PROVIDER", "NVIDIA").strip().upper()
    if provider not in {"NVIDIA", "GEMINI"}:
        raise EmbeddingProviderError("CONFIGURATION_INVALID")
    model_key = "GEMINI_EMBEDDING_MODEL" if provider == "GEMINI" else "NVIDIA_EMBEDDING_MODEL"
    default_model = DEFAULT_GEMINI_MODEL if provider == "GEMINI" else DEFAULT_NVIDIA_MODEL
    model = os.getenv(model_key, default_model).strip()
    if not model or len(model) > 200 or not re.fullmatch(r"[A-Za-z0-9._/-]+", model):
        raise EmbeddingProviderError("CONFIGURATION_INVALID")
    try:
        dimensions = int(os.getenv("RESQNET_EMBEDDING_DIMENSIONS", "2048"))
    except ValueError as exc:
        raise EmbeddingProviderError("CONFIGURATION_INVALID") from exc
    if dimensions != EMBEDDING_DIMENSION:
        raise EmbeddingProviderError("CONFIGURATION_INVALID")
    return EmbeddingProfile(provider=provider, model=model, dimensions=dimensions)


def get_embedding_profile(db=None) -> EmbeddingProfile:
    """Resolve DB administrator selection, falling back safely to env defaults."""
    if db is None:
        return _env_profile()
    try:
        from app.models.models import EmbeddingProviderSetting
        selected = db.query(EmbeddingProviderSetting).filter_by(id=1).first()
    except Exception:
        # Never guess a DB-selected provider after a settings read failure:
        # that could silently query a different vector space.
        raise EmbeddingProviderError("SETTINGS_UNAVAILABLE") from None
    if selected is None:
        return _env_profile()
    result = EmbeddingProfile(selected.provider, selected.model, selected.dimensions)
    if result.provider not in {"NVIDIA", "GEMINI"} or result.dimensions != EMBEDDING_DIMENSION:
        raise EmbeddingProviderError("CONFIGURATION_INVALID")
    if not re.fullmatch(r"[A-Za-z0-9._/-]{1,200}", result.model):
        raise EmbeddingProviderError("CONFIGURATION_INVALID")
    return result


def _timeout() -> tuple[float, float]:
    try:
        value = float(os.getenv("RESQNET_EMBEDDING_TIMEOUT_SECONDS", "30"))
    except (TypeError, ValueError):
        value = 30.0
    value = max(2.0, min(value, 60.0))
    return (min(5.0, value), value)


def _classify_status(status: int, body: str = "") -> str:
    safe_body = body.lower()[:4000]
    if status in {401, 403}:
        return "AUTHENTICATION_FAILED"
    if status == 429:
        return "RATE_LIMITED"
    if status == 410 or (status == 404 and any(x in safe_body for x in ("retired", "deprecated", "no longer available"))):
        return "MODEL_RETIRED"
    if status == 400 and "degraded" in safe_body:
        return "PROVIDER_DEGRADED"
    if status in {408, 504}:
        return "PROVIDER_TIMEOUT"
    if status >= 500:
        return "PROVIDER_UNAVAILABLE"
    if status == 400:
        return "INVALID_PROVIDER_REQUEST"
    return "PROVIDER_FAILURE"


def _transient(exc: BaseException) -> bool:
    if isinstance(exc, (requests.ConnectionError, requests.Timeout, TimeoutError)):
        return True
    if isinstance(exc, requests.HTTPError) and exc.response is not None:
        return exc.response.status_code in {408, 425, 429} or exc.response.status_code >= 500
    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", None)
    return status in {408, 425, 429} or (isinstance(status, int) and status >= 500)


def _call_with_retry(call):
    try:
        return Retrying(
            stop=stop_after_attempt(3),
            wait=wait_exponential(multiplier=0.5, min=0.5, max=4),
            retry=retry_if_exception(_transient),
            reraise=True,
        )(call)
    except EmbeddingProviderError:
        raise
    except requests.HTTPError as exc:
        response = exc.response
        raise EmbeddingProviderError(_classify_status(response.status_code, response.text if response else "")) from None
    except requests.Timeout:
        raise EmbeddingProviderError("PROVIDER_TIMEOUT") from None
    except TimeoutError:
        raise EmbeddingProviderError("PROVIDER_TIMEOUT") from None
    except requests.ConnectionError:
        raise EmbeddingProviderError("PROVIDER_UNAVAILABLE") from None
    except Exception as exc:
        response = getattr(exc, "response", None)
        status = getattr(response, "status_code", None)
        if isinstance(status, int):
            body = ""
            try:
                body = response.text
            except Exception:
                pass
            raise EmbeddingProviderError(_classify_status(status, body)) from None
        raise EmbeddingProviderError("PROVIDER_FAILURE") from None


def validate_embedding(vector: Any, dimensions: int = EMBEDDING_DIMENSION) -> list[float]:
    if not isinstance(vector, (list, tuple)):
        raise EmbeddingProviderError("INVALID_EMBEDDING_DIMENSIONS", "Embedding dimensions must be a numeric vector")
    if len(vector) != dimensions:
        actual = len(vector)
        raise EmbeddingProviderError(
            "INVALID_EMBEDDING_DIMENSIONS",
            f"Embedding dimensions mismatch: expected {dimensions}, received {actual}",
            expected_dimensions=dimensions,
            actual_dimensions=actual,
        )
    if any(isinstance(v, bool) or not isinstance(v, Real) or not math.isfinite(v) for v in vector):
        raise EmbeddingProviderError("INVALID_EMBEDDING_DIMENSIONS", "Embedding values must be finite numbers")
    if not any(vector):
        raise EmbeddingProviderError("INVALID_EMBEDDING_DIMENSIONS", "Embedding cannot be a zero vector")
    return [float(v) for v in vector]


def _require_key(profile: EmbeddingProfile) -> str:
    key = os.getenv("GEMINI_API_KEY" if profile.provider == "GEMINI" else "NVIDIA_API_KEY", "").strip()
    if not key:
        raise EmbeddingProviderError("CREDENTIALS_MISSING")
    return key


def _gemini_embed(texts: list[str], profile: EmbeddingProfile, task_type: str) -> list[list[float]]:
    key = _require_key(profile)
    requests_body = [{
        "model": f"models/{profile.model}",
        "content": {"parts": [{"text": text}]},
        "taskType": task_type,
        "outputDimensionality": profile.dimensions,
    } for text in texts]

    def call():
        response = requests.post(
            f"{GEMINI_ENDPOINT}/{profile.model}:batchEmbedContents",
            headers={"x-goog-api-key": key, "Content-Type": "application/json"},
            json={"requests": requests_body}, timeout=_timeout(),
        )
        response.raise_for_status()
        try:
            return response.json()
        except (ValueError, TypeError):
            raise EmbeddingProviderError("INVALID_PROVIDER_REQUEST") from None

    payload = _call_with_retry(call)
    rows = payload.get("embeddings") if isinstance(payload, dict) else None
    if (not isinstance(rows, list) or len(rows) != len(texts)
            or any(not isinstance(row, dict) or not isinstance(row.get("values"), list) for row in rows)):
        raise EmbeddingProviderError("INVALID_PROVIDER_REQUEST")
    return [validate_embedding(row["values"], profile.dimensions) for row in rows]


def generate_document_embeddings(texts: list[str], *, profile: EmbeddingProfile | None = None, db=None) -> list[list[float]]:
    if not texts or any(not isinstance(text, str) or not text.strip() for text in texts):
        raise ValueError("All embedding inputs must contain text")
    profile = profile or get_embedding_profile(db)
    if profile.provider == "GEMINI":
        vectors = _gemini_embed(texts, profile, "RETRIEVAL_DOCUMENT")
    else:
        _require_key(profile)
        from app.core.nvidia_client import get_nvidia_embeddings
        client = get_nvidia_embeddings(model=profile.model)
        vectors = _call_with_retry(lambda: client.embed_documents(texts))
        vectors = [validate_embedding(vector, profile.dimensions) for vector in vectors]
    if len(vectors) != len(texts):
        raise EmbeddingProviderError("INVALID_PROVIDER_REQUEST")
    return vectors


def generate_query_embedding(query: str, *, profile: EmbeddingProfile | None = None, db=None) -> list[float]:
    if not isinstance(query, str) or not query.strip():
        raise ValueError("Search query cannot be empty")
    profile = profile or get_embedding_profile(db)
    if profile.provider == "GEMINI":
        return _gemini_embed([query], profile, "RETRIEVAL_QUERY")[0]
    _require_key(profile)
    from app.core.nvidia_client import get_nvidia_embeddings
    client = get_nvidia_embeddings(model=profile.model)
    return validate_embedding(_call_with_retry(lambda: client.embed_query(query)), profile.dimensions)


def provider_health(db=None, *, probe: bool = False) -> dict[str, object]:
    """Content-free health result; network probes require explicit opt-in."""
    try:
        profile = get_embedding_profile(db)
        if not os.getenv("GEMINI_API_KEY" if profile.provider == "GEMINI" else "NVIDIA_API_KEY", "").strip():
            category = "CREDENTIALS_MISSING"
        elif not probe:
            category = "CONFIGURED"
        else:
            generate_query_embedding("ResQNet embedding provider health probe", profile=profile)
            category = "HEALTHY"
    except EmbeddingProviderError as exc:
        category = exc.category
        profile = locals().get("profile")
        if profile is None:
            profile = EmbeddingProfile("NVIDIA", DEFAULT_NVIDIA_MODEL, EMBEDDING_DIMENSION)
        dimension_diagnostic = {
            "expected_dimensions": exc.expected_dimensions,
            "actual_dimensions": exc.actual_dimensions,
        }
    except Exception:
        category = "PROVIDER_FAILURE"
        profile = locals().get("profile") or EmbeddingProfile("NVIDIA", DEFAULT_NVIDIA_MODEL, EMBEDDING_DIMENSION)
        dimension_diagnostic = {}
    else:
        dimension_diagnostic = {}
    return {"status": "HEALTHY" if category == "HEALTHY" else ("DEGRADED" if category not in {"CONFIGURED"} else "CONFIGURED"),
            "category": category, "provider": profile.provider, "model": profile.model,
            "dimensions": profile.dimensions, "probe_performed": bool(probe),
            **{key: value for key, value in dimension_diagnostic.items() if value is not None}}
