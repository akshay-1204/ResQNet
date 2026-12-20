"""Redact credentials from errors before writing them to diagnostics."""
from __future__ import annotations

import os
import re
import uuid
import traceback
from pathlib import Path
from collections.abc import Iterable

from sqlalchemy.exc import SQLAlchemyError

_URL_CREDENTIALS = re.compile(r"(?i)(\b[a-z][a-z0-9+.-]*://[^\s:/@]+:)[^\s/@]+(@)")
_AUTHORIZATION = re.compile(r"(?i)(\bauthorization\b\s*[:=]\s*)(?:bearer\s+)?[^\s,;&]+")
_KEYED_SECRET = re.compile(
    r"(?i)(\b(?:password|passwd|pass|pwd|secret|token|api[_-]?key|access[_-]?key)\b\s*[:=]\s*)([^\s,;&]+)"
)
_BEARER = re.compile(r"(?i)(\bbearer\s+)[A-Za-z0-9._~+/-]+=*")
_SECRET_ENV_NAME = re.compile(
    r"(?i)(password|passwd|secret|token|api[_-]?key|access[_-]?key|private[_-]?key|"
    r"database_url|smtp_.*(user|pass|credential)|hmac[_-]?key|encryption[_-]?key)"
)


def sanitize_diagnostic(message: object, *, secrets: Iterable[str] = ()) -> str:
    """Return safe diagnostic text with URLs, labeled secrets and known values redacted.

    Callers should still prefer fixed error messages at trust boundaries. This
    helper is a defense in depth for errors that need a useful safe summary.
    """
    safe = str(message)
    known = [value for value in secrets if isinstance(value, str) and len(value) >= 4]
    known.extend(
        value
        for key, value in os.environ.items()
        if _SECRET_ENV_NAME.search(key) and isinstance(value, str) and len(value) >= 4
    )
    for value in sorted(set(known), key=len, reverse=True):
        safe = safe.replace(value, "[REDACTED]")
    safe = _URL_CREDENTIALS.sub(r"\1[REDACTED]\2", safe)
    safe = _AUTHORIZATION.sub(r"\1[REDACTED]", safe)
    safe = _KEYED_SECRET.sub(r"\1[REDACTED]", safe)
    safe = _BEARER.sub(r"\1[REDACTED]", safe)
    return safe


SUPERVISOR_FAILURE_CATEGORIES = frozenset({
    "NVIDIA_AUTHENTICATION_FAILURE",
    "NVIDIA_RATE_LIMITED",
    "NVIDIA_MODEL_OR_REQUEST_FAILURE",
    "NVIDIA_PROVIDER_UNAVAILABLE",
    "NVIDIA_PROVIDER_FAILURE",
    "STRUCTURED_OUTPUT_FAILURE",
    "LANGGRAPH_CHECKPOINT_FAILURE",
    "CHECKPOINT_INITIALIZATION_FAILURE",
    "APPLICATION_HTTP_REJECTION",
    "DATABASE_TRANSACTION_FAILURE",
    "INTERNAL_WORKFLOW_FAILURE",
})

SUPERVISOR_FAILURE_STAGES = frozenset({
    "EXECUTION_RECORD_PERSISTENCE",
    "INTAKE_PROCESSING",
    "SPECIALIST_ANALYSIS",
    "APPROVAL_CHECKPOINT_INITIALIZATION",
    "APPROVAL_RECORD_PERSISTENCE",
    "FAILURE_FINALIZATION",
})


def _provider_status_category(status: object) -> str | None:
    if status in {401, 403}:
        return "NVIDIA_AUTHENTICATION_FAILURE"
    if status == 429:
        return "NVIDIA_RATE_LIMITED"
    if status in {400, 404, 422}:
        return "NVIDIA_MODEL_OR_REQUEST_FAILURE"
    if isinstance(status, int) and status >= 500:
        return "NVIDIA_PROVIDER_FAILURE"
    if isinstance(status, int) and 400 <= status < 500:
        return "NVIDIA_MODEL_OR_REQUEST_FAILURE"
    return None


def classify_supervisor_failure(exc: BaseException, stage: str) -> str:
    """Classify only exception type and provider status, never its message."""
    stage = stage if stage in SUPERVISOR_FAILURE_STAGES else "SPECIALIST_ANALYSIS"
    chain: list[BaseException] = []
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen and len(chain) < 6:
        seen.add(id(current))
        chain.append(current)
        current = current.__cause__ or current.__context__

    typed_chain = [
        (item, type(item).__module__.casefold(), type(item).__name__.casefold())
        for item in chain
    ]

    if any(module == "fastapi.exceptions" and name == "httpexception" for _, module, name in typed_chain):
        return "APPLICATION_HTTP_REJECTION"

    if stage == "APPROVAL_CHECKPOINT_INITIALIZATION" and (
        any("checkpoint" in module or "checkpoint" in name for _, module, name in typed_chain)
        or any(module.startswith(("psycopg", "psycopg2")) for _, module, _ in typed_chain)
    ):
        return "LANGGRAPH_CHECKPOINT_FAILURE"
    if any(isinstance(item, SQLAlchemyError) for item in chain):
        return "DATABASE_TRANSACTION_FAILURE"

    # Only interpret status codes from provider-client exceptions as NVIDIA
    # failures. A FastAPI HTTPException raised by application logic can also
    # carry a 4xx/5xx response and must not be mislabeled as provider failure.
    try:
        from openai import APIConnectionError, APIStatusError, APITimeoutError

        for item, module, _ in typed_chain:
            if isinstance(item, APIStatusError):
                return _provider_status_category(getattr(item, "status_code", None)) or "NVIDIA_PROVIDER_FAILURE"
            if isinstance(item, (APIConnectionError, APITimeoutError)):
                return "NVIDIA_PROVIDER_UNAVAILABLE"
            is_http_client_error = module == "httpx" or module.startswith(("httpx.", "requests."))
            if is_http_client_error:
                response = getattr(item, "response", None)
                provider_status = _provider_status_category(getattr(response, "status_code", None))
                if provider_status is not None:
                    return provider_status
    except ImportError:
        pass

    if any(
        module.startswith(("requests.", "urllib3.")) or module == "httpx" or module.startswith("httpx.")
        for _, module, _ in typed_chain
    ):
        return "NVIDIA_PROVIDER_UNAVAILABLE"
    if any("checkpoint" in module or "checkpoint" in name for _, module, name in typed_chain):
        return "LANGGRAPH_CHECKPOINT_FAILURE"
    if any(
        (type(item).__name__ == "ValueError" and item.args == ("INVALID_STRUCTURED_INTAKE_OUTPUT",))
        or (stage in {"INTAKE_PROCESSING", "SPECIALIST_ANALYSIS"} and (
            module.startswith("json.") or module in {"json", "pydantic_core._pydantic_core"}
            or name in {"validationerror", "jsondecodeerror", "outputparserexception"}
        ))
        for item, module, name in typed_chain
    ):
        return "STRUCTURED_OUTPUT_FAILURE"
    if stage == "APPROVAL_CHECKPOINT_INITIALIZATION":
        return "CHECKPOINT_INITIALIZATION_FAILURE"
    return "INTERNAL_WORKFLOW_FAILURE"


def supervisor_failure_record(exc: BaseException, *, stage: str, correlation_reference: str) -> dict[str, str]:
    """Build a bounded record with no exception text, payload, or credentials."""
    safe_stage = stage if stage in SUPERVISOR_FAILURE_STAGES else "SPECIALIST_ANALYSIS"
    safe_correlation = (
        correlation_reference
        if isinstance(correlation_reference, str)
        and re.fullmatch(r"supervisor-[a-f0-9]{32}", correlation_reference)
        else "supervisor-" + uuid.uuid4().hex
    )
    chain: list[BaseException] = []
    current: BaseException | None = exc
    seen: set[int] = set()
    while current is not None and id(current) not in seen and len(chain) < 6:
        seen.add(id(current))
        chain.append(current)
        current = current.__cause__ or current.__context__
    allowed_agents = {"INTAKE", "LOCATION", "POLICY", "RESOURCE", "SHELTER", "VOLUNTEER", "ALLOCATION", "SUPERVISOR", "NOTIFICATION"}
    agent = next((getattr(item, "_resqnet_specialist_agent", None) for item in chain
                  if getattr(item, "_resqnet_specialist_agent", None) in allowed_agents), None)
    exception_class = next((type(item).__name__ for item in chain
                            if re.fullmatch(r"[A-Za-z][A-Za-z0-9]{0,63}", type(item).__name__)), "UnknownError")
    http_status = next((getattr(item, "status_code", None) for item in chain
                        if type(item).__module__ == "fastapi.exceptions"
                        and isinstance(getattr(item, "status_code", None), int)
                        and 400 <= item.status_code <= 599), None)
    failure_location = "unavailable"
    frames = [frame for item in chain for frame in traceback.extract_tb(item.__traceback__)]
    if frames:
        frame = frames[-1]
        frame_path = Path(frame.filename)
        parts = frame_path.parts
        if "site-packages" in parts:
            tail = parts[parts.index("site-packages") + 1:]
            safe_path = "site-packages/" + "/".join(tail[-5:])
        elif "app" in parts:
            safe_path = "app/" + "/".join(parts[parts.index("app") + 1:])
        elif "tests" in parts:
            safe_path = "tests/" + "/".join(parts[parts.index("tests") + 1:])
        else:
            safe_path = "source/" + frame_path.name
        safe_path = re.sub(r"[^A-Za-z0-9_./-]", "_", safe_path)[:180]
        safe_function = re.sub(r"[^A-Za-z0-9_.<>-]", "_", frame.name)[:80]
        failure_location = f"{safe_path}:{frame.lineno}:{safe_function}"
    return {
        "failure_category": classify_supervisor_failure(exc, safe_stage),
        "failure_stage": safe_stage,
        "correlation_reference": safe_correlation,
        "specialist_agent": agent or "UNKNOWN",
        "exception_class": exception_class,
        "failure_location": failure_location,
        "http_status": str(http_status) if http_status is not None else "",
    }
