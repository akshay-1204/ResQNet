
import os
from functools import lru_cache

from dotenv import load_dotenv
from langchain.chat_models import init_chat_model
from langchain_nvidia_ai_endpoints import NVIDIAEmbeddings
import requests
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential
from app.core.safe_tracing import disable_automatic_tracing

load_dotenv()


# Embedding model
NVIDIA_MODEL = os.getenv("NVIDIA_EMBEDDING_MODEL", "nvidia/nemotron-3.5-embed-1b")

# Chat model
NVIDIA_CHAT_MODEL = os.getenv(
    "NVIDIA_CHAT_MODEL",
    "meta/llama-3.3-70b-instruct"
)


def _chat_timeout_seconds() -> float:
    try:
        configured = float(os.getenv("RESQNET_CHAT_TIMEOUT_SECONDS", "25"))
    except (TypeError, ValueError):
        configured = 25.0
    return max(5.0, min(configured, 60.0))


def configured_output_tokens(name: str, default: int, *, maximum: int = 2048) -> int:
    """Read a bounded model output budget without allowing unbounded requests."""
    try:
        value = int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        value = default
    return max(128, min(value, maximum))


@lru_cache(maxsize=1)
def get_nvidia_chat_model():
    """Return the single shared LangChain chat model for ResQNet.

    Provider-managed SDK tracing is explicitly disabled; callers wrap each
    invocation in ResQNet's content-free allowlisted telemetry.
    """
    disable_automatic_tracing()
    if not os.getenv("NVIDIA_API_KEY", "").strip():
        raise ValueError("NVIDIA chat provider is not configured")
    return init_chat_model(
        NVIDIA_CHAT_MODEL,
        model_provider="nvidia",
        temperature=0.2,
        timeout=_chat_timeout_seconds(),
        usage_telemetry_enabled=False,
    )


def _transient_chat_error(exc: BaseException) -> bool:
    """Retry only network/timeouts and explicitly transient provider statuses."""
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen and len(seen) < 6:
        seen.add(id(current))
        if isinstance(current, (requests.ConnectionError, requests.Timeout, TimeoutError)):
            return True
        response = getattr(current, "response", None)
        status = getattr(response, "status_code", None)
        if status in {408, 425, 429} or (isinstance(status, int) and status >= 500):
            return True
        status = getattr(current, "status_code", None)
        if status in {408, 425, 429} or (isinstance(status, int) and status >= 500):
            return True
        current = current.__cause__ or current.__context__
    return False


@retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=0.5, min=0.5, max=4),
    retry=retry_if_exception(_transient_chat_error),
    reraise=True,
)
def invoke_chat_model(model, messages):
    """Invoke a centralized NVIDIA LangChain model with bounded safe retries."""
    return model.invoke(messages)


def get_nvidia_embeddings(model: str | None = None) -> NVIDIAEmbeddings:
    """
    Create the NVIDIA embeddings client.

    Used for document and query embeddings.
    """

    api_key = os.getenv("NVIDIA_API_KEY")

    if not api_key:
        raise ValueError(
            "NVIDIA_API_KEY is missing from .env"
        )

    try:
        timeout = float(os.getenv("RESQNET_EMBEDDING_TIMEOUT_SECONDS", "30"))
    except (TypeError, ValueError):
        timeout = 30.0
    timeout = max(5.0, min(timeout, 60.0))
    return NVIDIAEmbeddings(
        model=model or NVIDIA_MODEL,
        api_key=api_key,
        truncate="END",
        timeout=timeout,
    )
