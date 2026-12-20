"""Focused QA HITL payload contract and uncertainty acknowledgment checks."""

import ast
import re
from pathlib import Path

from app.schemas.approval import ApprovalDecisionUpdate


def _runner_function(name: str, namespace: dict):
    source = Path(__file__).resolve().parents[1] / ".resqnet_qa_agentic_acceptance.py"
    tree = ast.parse(source.read_text(encoding="utf-8-sig"))
    function = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == name)
    exec(compile(ast.Module(body=[function], type_ignores=[]), str(source), "exec"), namespace)
    return namespace[name]


def test_qa_approval_payload_explicitly_acknowledges_uncertainty_and_missing_evidence():
    build = _runner_function("qa_approval_decision_payload", {})
    payload = build(location_uncertain=True)
    validated = ApprovalDecisionUpdate.model_validate(payload)
    assert validated.decision == "APPROVED"
    assert validated.location_uncertainty_acknowledged is True
    assert "without applicable policy citations" in validated.remarks.casefold()
    assert "SYNTHETIC_QA_ONLY" in validated.remarks


def test_qa_approval_payload_does_not_acknowledge_when_location_is_certain():
    build = _runner_function("qa_approval_decision_payload", {})
    payload = build(location_uncertain=False)
    validated = ApprovalDecisionUpdate.model_validate(payload)
    assert validated.location_uncertainty_acknowledged is False


class _Response:
    status_code = 422

    @staticmethod
    def json():
        return {"detail": "Explicit administrator acknowledgment of the uncertain incident location is required."}


def test_runner_maps_location_acknowledgment_422_without_echoing_detail():
    summarize = _runner_function("safe_error_summary", {"re": re})
    code, category = summarize(_Response())
    assert code == "LOCATION_UNCERTAINTY_ACKNOWLEDGMENT_REQUIRED"
    assert category == "APPROVAL_REVIEW_GATE;location_uncertainty_acknowledgment=True"
