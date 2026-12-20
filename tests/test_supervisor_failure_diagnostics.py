"""Bounded Supervisor diagnostics retain useful, non-sensitive context."""

from app.core.safe_diagnostics import supervisor_failure_record
from fastapi import HTTPException


def test_failure_record_includes_allowlisted_specialist_and_exception_only():
    error = PermissionError("PRIVATE_DOCUMENT_NAME_AND_USER_CONTENT")
    error._resqnet_specialist_agent = "POLICY"

    record = supervisor_failure_record(
        error,
        stage="SPECIALIST_ANALYSIS",
        correlation_reference="supervisor-" + "a" * 32,
    )

    assert record["failure_category"] == "INTERNAL_WORKFLOW_FAILURE"
    assert record["failure_stage"] == "SPECIALIST_ANALYSIS"
    assert record["specialist_agent"] == "POLICY"
    assert record["exception_class"] == "PermissionError"
    assert "PRIVATE_DOCUMENT" not in repr(record)
    assert "message" not in record


def test_failure_record_does_not_trust_unrecognized_agent_label():
    error = RuntimeError("sensitive detail")
    error._resqnet_specialist_agent = "PRIVATE_VALUE"

    record = supervisor_failure_record(
        error,
        stage="SPECIALIST_ANALYSIS",
        correlation_reference="supervisor-" + "b" * 32,
    )

    assert record["specialist_agent"] == "UNKNOWN"
    assert record["exception_class"] == "RuntimeError"
    assert "PRIVATE_VALUE" not in repr(record)


def _raise_checkpoint_type_error():
    raise TypeError("PRIVATE_CONNECTION_DETAIL")


def test_checkpoint_diagnostic_reports_safe_type_category_and_location():
    try:
        _raise_checkpoint_type_error()
    except TypeError as error:
        record = supervisor_failure_record(
            error,
            stage="APPROVAL_CHECKPOINT_INITIALIZATION",
            correlation_reference="supervisor-" + "c" * 32,
        )

    assert record["failure_category"] == "CHECKPOINT_INITIALIZATION_FAILURE"
    assert record["exception_class"] == "TypeError"
    assert record["failure_location"].endswith(":_raise_checkpoint_type_error")
    assert "PRIVATE_CONNECTION_DETAIL" not in repr(record)


def test_http_validation_exception_is_not_classified_as_checkpointer_failure():
    record = supervisor_failure_record(
        HTTPException(status_code=409, detail="PRIVATE BUSINESS DETAIL"),
        stage="APPROVAL_CHECKPOINT_INITIALIZATION",
        correlation_reference="supervisor-" + "d" * 32,
    )
    assert record["failure_category"] == "APPLICATION_HTTP_REJECTION"
    assert record["exception_class"] == "HTTPException"
    assert record["http_status"] == "409"
    assert "PRIVATE BUSINESS DETAIL" not in repr(record)
