"""Opt-in LangSmith telemetry carrying allowlisted operational metadata only.

ResQNet intentionally does not enable LangChain's automatic tracing. Agent
inputs, chat messages, model prompts, graph state, documents and exception
messages can contain private data. This module emits explicit, content-free
completed runs to LangSmith only when the operator enables the feature and
supplies a key. No streaming events or inbound trace-propagation headers are
used.
"""
from __future__ import annotations

import asyncio
import contextvars
import hashlib
import os
import queue
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import wraps
from typing import Any, Callable, TypeVar
from urllib.parse import urlparse
from uuid import UUID, uuid4


_OP_COMPONENT = {
    "agent.intake": "agent",
    "agent.location": "agent",
    "agent.policy": "agent",
    "agent.resource": "agent",
    "agent.shelter": "agent",
    "agent.volunteer": "agent",
    "agent.allocation": "agent",
    "agent.supervisor": "agent",
    "agent.notification": "agent",
    "workflow.intake": "workflow",
    "workflow.location": "workflow",
    "workflow.supervisor": "workflow",
    "workflow.approval_start": "workflow",
    "workflow.approval_resume": "workflow",
    "workflow.chatbot": "workflow",
    "rag.answer": "rag",
    "rag.retrieval": "rag",
    "chatbot.turn": "chatbot",
    "llm.nvidia.chat": "llm",
}
_AGENTS = {"INTAKE", "LOCATION", "POLICY", "RESOURCE", "SHELTER", "VOLUNTEER", "ALLOCATION", "SUPERVISOR", "NOTIFICATION"}
_METRIC_KEYS = {
    "input_tokens", "output_tokens", "total_tokens", "retrieved_chunks",
    "evidence_found", "agents_executed", "agents_skipped", "llm_result",
    "chat_fallback_category",
}
_METRIC_ENUMS = {
    "llm_result": {"COMPLETED", "FALLBACK"},
    "chat_fallback_category": {
        "PROVIDER_AUTHENTICATION_FAILED", "PROVIDER_RATE_LIMITED", "PROVIDER_TIMEOUT",
        "PROVIDER_UNAVAILABLE", "PROVIDER_REQUEST_REJECTED", "PROVIDER_CALL_FAILED",
        "PROVIDER_AUTHENTICATION_FAILED",
        "MODEL_OUTPUT_TRUNCATED", "MODEL_OUTPUT_EMPTY", "POLICY_DRAFT_ONLY",
        "POLICY_EVIDENCE_UNAVAILABLE", "MODEL_OUTPUT_REDACTED",
        "MODEL_OUTPUT_INTERNAL_PLACEHOLDER", "MODEL_OUTPUT_INVALID_CITATION",
        "MODEL_OUTPUT_CITATION_REQUIRED", "ROLE_UNSUPPORTED", "FALLBACK_UNCLASSIFIED",
    },
}
_MODEL_ID_PATTERN = re.compile(r"nvidia/[A-Za-z0-9._/-]{1,120}")
_current_span: contextvars.ContextVar["_Span | None"] = contextvars.ContextVar("resqnet_safe_trace_span", default=None)
_queue: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=256)
_worker_lock = threading.Lock()
_worker_started = False
_client_lock = threading.Lock()
_cached_client: Any | None = None
_cached_client_fingerprint: tuple[str | None, str] | None = None
_T = TypeVar("_T")


@dataclass
class _Span:
    operation: str
    trace_id: UUID
    run_id: UUID
    parent_run_id: UUID | None
    dotted_order: str
    metrics: dict[str, Any] = field(default_factory=dict)


def disable_automatic_tracing() -> None:
    """Disable SDK environment-driven tracing; only explicit safe runs are used."""
    os.environ["LANGCHAIN_TRACING_V2"] = "false"
    os.environ["LANGSMITH_TRACING"] = "false"


def _enabled_configuration() -> tuple[str, str, str | None] | None:
    enabled = os.getenv("RESQNET_LANGSMITH_TRACING", "false").strip().lower() in {"1", "true", "yes", "on"}
    api_key = os.getenv("LANGSMITH_API_KEY", "").strip()
    project = os.getenv("LANGSMITH_PROJECT", "").strip()
    endpoint = os.getenv("LANGSMITH_ENDPOINT", "").strip() or None
    if not enabled or not api_key or not project or len(project) > 100 or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_. -]*", project):
        return None
    if endpoint:
        parsed = urlparse(endpoint)
        local_http = parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
        if parsed.scheme != "https" and not local_http:
            return None
        if not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
            return None
    return api_key, project, endpoint


def langsmith_ready() -> bool:
    """True only when explicit tracing, a key and a valid project are configured."""
    return _enabled_configuration() is not None


def diagnostic_status() -> dict[str, bool]:
    """Return non-secret configuration booleans for an operator health check."""
    return {
        "safe_tracing_ready": langsmith_ready(),
        "langsmith_key_configured": bool(os.getenv("LANGSMITH_API_KEY", "").strip()),
        "project_matches_resqnet": os.getenv("LANGSMITH_PROJECT", "").strip() == "resqnet",
        "automatic_tracing_disabled": all(
            os.getenv(name, "false").strip().lower() not in {"1", "true", "yes", "on"}
            for name in ("LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2")
        ),
    }


def _send_payload(payload: dict[str, Any]) -> None:
    """Upload one already-sanitized, completed run; always called off-thread."""
    global _cached_client, _cached_client_fingerprint
    config = _enabled_configuration()
    if config is None:
        return
    api_key, project, endpoint = config
    try:
        fingerprint = (endpoint, hashlib.sha256(api_key.encode("utf-8")).hexdigest())
        with _client_lock:
            if _cached_client is None or _cached_client_fingerprint != fingerprint:
                from langsmith import Client

                previous_client = _cached_client
                _cached_client = Client(
                    api_key=api_key,
                    api_url=endpoint,
                    timeout_ms=3000,
                    auto_batch_tracing=False,
                    hide_inputs=True,
                    hide_outputs=True,
                    hide_metadata=False,
                    omit_traced_runtime_info=True,
                )
                _cached_client_fingerprint = fingerprint
                if previous_client is not None:
                    try:
                        previous_client.close()
                    except Exception:
                        pass
            client = _cached_client
        client.create_run(
            id=payload["run_id"],
            trace_id=payload["trace_id"],
            parent_run_id=payload.get("parent_run_id"),
            dotted_order=payload["dotted_order"],
            name=payload["operation"],
            run_type="chain",
            project_name=project,
            inputs={},
            outputs={},
            start_time=payload["start_time"],
            end_time=payload["end_time"],
            error="operation_failed" if payload["status"] == "error" else None,
            extra={"metadata": payload["metadata"]},
            tags=["resqnet", "allowlisted-operations"],
        )
    except Exception:
        # Observability is best-effort and must never affect an operation.
        return


def _worker() -> None:
    while True:
        payload = _queue.get()
        try:
            _send_payload(payload)
        finally:
            _queue.task_done()


def _enqueue(payload: dict[str, Any]) -> None:
    global _worker_started
    if not langsmith_ready():
        return
    try:
        with _worker_lock:
            if not _worker_started:
                thread = threading.Thread(target=_worker, name="resqnet-safe-tracing", daemon=True)
                thread.start()
                _worker_started = True
        _queue.put_nowait(payload)
    except Exception:
        # Drop telemetry under pressure; never block request or graph work.
        return


class trace_operation:
    """Record duration and outcome for a fixed operation label, never its data."""

    def __init__(self, operation: str):
        if operation not in _OP_COMPONENT:
            raise ValueError("Trace operation is not allowlisted")
        self.operation = operation
        self._token: contextvars.Token | None = None
        self._span: _Span | None = None
        self._started = 0.0
        self._start_time: datetime | None = None
        self._failed = False

    def __enter__(self) -> "trace_operation":
        parent = _current_span.get()
        self._started = time.perf_counter()
        self._start_time = datetime.now(timezone.utc)
        time_component = self._start_time.strftime("%Y%m%dT%H%M%S%fZ")
        run_id = uuid4()
        trace_id = parent.trace_id if parent else run_id
        dotted_order = (
            f"{parent.dotted_order}.{time_component}{run_id}"
            if parent
            else f"{time_component}{trace_id}"
        )
        self._span = _Span(
            operation=self.operation,
            trace_id=trace_id,
            run_id=run_id,
            parent_run_id=parent.run_id if parent else None,
            dotted_order=dotted_order,
        )
        self._token = _current_span.set(self._span)
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        # Record only failure status, never exception details.
        self._failed = exc_type is not None
        del exc, tb
        if self._span is None or self._start_time is None:
            return False
        end_time = datetime.now(timezone.utc)
        metadata: dict[str, Any] = {
            "resqnet_component": _OP_COMPONENT[self.operation],
            "resqnet_operation": self.operation,
            "status": "error" if self._failed else "success",
            "duration_ms": max(0, int((time.perf_counter() - self._started) * 1000)),
        }
        metadata.update(self._span.metrics)
        if _current_span.get() is self._span:
            _current_span.reset(self._token)
        try:
            _enqueue({
                "operation": self.operation,
                "run_id": self._span.run_id,
                "trace_id": self._span.trace_id,
                "parent_run_id": self._span.parent_run_id,
                "dotted_order": self._span.dotted_order,
                "start_time": self._start_time,
                "end_time": end_time,
                "status": "error" if self._failed else "success",
                "metadata": metadata,
            })
        except Exception:
            # Defend the caller even if queue setup itself fails unexpectedly.
            pass
        return False

    def failed(self) -> None:
        self._failed = True


def record_llm_usage(model: str, usage: Any) -> None:
    """Attach token counts from an LLM response to the active safe span."""
    span = _current_span.get()
    if span is None or not _is_configured_chat_model(model) or usage is None:
        return
    prompt = _usage_value(usage, "input_tokens", "prompt_tokens")
    completion = _usage_value(usage, "output_tokens", "completion_tokens")
    total = _usage_value(usage, "total_tokens")
    for key, value in (("input_tokens", prompt), ("output_tokens", completion), ("total_tokens", total)):
        if type(value) is int and 0 <= value <= 2_000_000:
            span.metrics[key] = value
    span.metrics["llm_model"] = model


def _is_configured_chat_model(model: str) -> bool:
    configured = os.getenv("NVIDIA_CHAT_MODEL", "").strip()
    return bool(configured and model == configured and _MODEL_ID_PATTERN.fullmatch(model))


def _usage_value(usage: Any, *names: str) -> Any:
    for name in names:
        value = usage.get(name) if isinstance(usage, dict) else getattr(usage, name, None)
        if type(value) is int and 0 <= value <= 2_000_000:
            return value
    return None


def invoke_llm_safely(model: str, invoke: Callable[[], _T]) -> _T:
    """Run one provider request and emit only model, duration, usage and outcome."""
    if not _is_configured_chat_model(model):
        return invoke()
    with trace_operation("llm.nvidia.chat"):
        response = invoke()
        usage = getattr(response, "usage_metadata", None) or getattr(response, "usage", None)
        record_llm_usage(model, usage)
        return response


def record_routing(executed: list[str] | tuple[str, ...], skipped: list[str] | tuple[str, ...]) -> None:
    """Record only validated agent labels, never free-form skip reasons or state."""
    span = _current_span.get()
    if span is None:
        return
    safe_executed = sorted({item.upper() for item in executed if isinstance(item, str) and item.upper() in _AGENTS})
    safe_skipped = sorted({item.upper() for item in skipped if isinstance(item, str) and item.upper() in _AGENTS})
    span.metrics["agents_executed"] = safe_executed
    span.metrics["agents_skipped"] = safe_skipped


def record_metric(name: str, value: int | float | bool | str) -> None:
    """Attach a numeric/boolean allowlisted operational metric to the active span."""
    span = _current_span.get()
    if span is None or name not in _METRIC_KEYS:
        return
    if type(value) is bool:
        span.metrics[name] = value
    elif type(value) is str and value in _METRIC_ENUMS.get(name, set()):
        span.metrics[name] = value
    elif type(value) in {int, float} and value >= 0 and value < 2_000_000:
        span.metrics[name] = value


if __name__ == "__main__":
    disable_automatic_tracing()
    print(" ".join(f"{key.upper()}={str(value).upper()}" for key, value in diagnostic_status().items()))


def traced(operation: str) -> Callable[[Callable[..., _T]], Callable[..., _T]]:
    """Decorator that records fixed labels and timings without inspecting args/results."""
    if operation not in _OP_COMPONENT:
        raise ValueError("Trace operation is not allowlisted")

    def decorate(function: Callable[..., _T]) -> Callable[..., _T]:
        if asyncio.iscoroutinefunction(function):
            @wraps(function)
            async def async_wrapper(*args: Any, **kwargs: Any):
                span = trace_operation(operation)
                try:
                    with span:
                        return await function(*args, **kwargs)
                except Exception:
                    span.failed()
                    raise
            return async_wrapper  # type: ignore[return-value]

        @wraps(function)
        def wrapper(*args: Any, **kwargs: Any):
            span = trace_operation(operation)
            try:
                with span:
                    return function(*args, **kwargs)
            except Exception:
                span.failed()
                raise
        return wrapper  # type: ignore[return-value]
    return decorate


# Fail closed for implicit callbacks even if a host process exported the generic
# LangChain tracing switch. ResQNet's own explicit safe spans are independent.
disable_automatic_tracing()
