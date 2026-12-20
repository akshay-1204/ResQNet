"""Regression checks for the guarded QA Supervisor proposal payload."""
import ast
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.schemas.supervisor_agent import SupervisorProposalInput

PRIVATE_RUNNER = Path(__file__).resolve().parents[1] / ".resqnet_qa_agentic_acceptance.py"
PRIVATE_RUNNER_SKIP = pytest.mark.skipif(
    not PRIVATE_RUNNER.is_file(),
    reason="owner-only QA acceptance runner is intentionally excluded from published CI",
)


class _Response:
    def __init__(self, detail, status_code=422):
        self.status_code = status_code
        self._detail = detail

    def json(self):
        return {"detail": self._detail}


def _runner_error_summary():
    source = PRIVATE_RUNNER
    tree = ast.parse(source.read_text(encoding="utf-8"))
    function = next(
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "safe_error_summary"
    )
    isolated_module = ast.Module(body=[function], type_ignores=[])
    namespace = {}
    exec(compile(isolated_module, str(source), "exec"), namespace)
    return namespace["safe_error_summary"]


def _runner_policy_selection_fields():
    source = PRIVATE_RUNNER
    tree = ast.parse(source.read_text(encoding="utf-8"))
    function = next(
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "policy_selection_fields"
    )
    namespace = {}
    exec(compile(ast.Module(body=[function], type_ignores=[]), str(source), "exec"), namespace)
    return namespace["policy_selection_fields"]


def test_supervisor_schema_requires_policy_document_and_question_together():
    invalid_payload = {
        "request_id": 21,
        "reviewer_id": 1,
        "policy_question": "synthetic-only diagnostic marker",
    }
    with pytest.raises(ValidationError) as raised:
        SupervisorProposalInput.model_validate(invalid_payload)
    error = raised.value.errors()[0]
    assert error["type"] == "value_error"
    assert "Policy document ID and question" in error["msg"]

    valid = SupervisorProposalInput.model_validate({
        **invalid_payload,
        "policy_document_id": 7,
    })
    assert valid.policy_document_id == 7
    assert valid.policy_question == "synthetic-only diagnostic marker"


@PRIVATE_RUNNER_SKIP
def test_runner_reports_safe_policy_pair_validation_without_echoing_values():
    summarize = _runner_error_summary()
    response = _Response([{
        "type": "value_error",
        "loc": ["body"],
        "msg": "Value error; private input suppressed",
        "input": {"policy_question": "PRIVATE_MARKER_SHOULD_NOT_APPEAR"},
    }])
    code, category = summarize(response, payload={"policy_question": "PRIVATE_MARKER_SHOULD_NOT_APPEAR"})
    assert code == "POLICY_DOCUMENT_QUESTION_PAIR_REQUIRED"
    assert category == "PYDANTIC_SCHEMA_VALIDATION;fields=policy_document_id,policy_question;types=value_error"
    assert "PRIVATE_MARKER" not in category


@PRIVATE_RUNNER_SKIP
def test_runner_reports_only_allowlisted_validation_fields_and_types():
    summarize = _runner_error_summary()
    response = _Response([{
        "type": "greater_than",
        "loc": ["body", "request_id"],
        "input": "PRIVATE_MARKER_SHOULD_NOT_APPEAR",
    }])
    code, category = summarize(response)
    assert code == "REQUEST_SCHEMA_VALIDATION"
    assert category == "PYDANTIC_SCHEMA_VALIDATION;fields=request_id;types=greater_than"
    assert "PRIVATE_MARKER" not in category


@PRIVATE_RUNNER_SKIP
def test_runner_maps_known_reviewer_business_error_to_safe_code():
    summarize = _runner_error_summary()
    code, category = summarize(_Response("Reviewer must be an active administrator"))
    assert (code, category) == ("REVIEWER_NOT_ACTIVE_ADMIN", "SUPERVISOR_REVIEWER_RULE")


@PRIVATE_RUNNER_SKIP
def test_runner_does_not_explicitly_select_non_applicable_qa_policy():
    select = _runner_policy_selection_fields()
    assert select("SYNTHETIC_QA_ONLY", 17) == {}
    assert select("FOOD", 17) == {
        "policy_document_id": 17,
        "policy_question": "What applicable synthetic QA constraints apply to this test scenario?",
    }
    assert select("GENERAL", 17)["policy_document_id"] == 17
