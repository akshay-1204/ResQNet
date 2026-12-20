"""Regression checks for the Supervisor-to-approval database visibility contract."""

import ast
from pathlib import Path

import pytest

PRIVATE_RUNNER = Path(__file__).resolve().parents[1] / ".resqnet_qa_agentic_acceptance.py"

def _function_body(path: Path, function_name: str):
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    return next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == function_name)


def test_completed_supervisor_run_is_flushed_before_approval_query():
    root = Path(__file__).resolve().parents[1]
    function = _function_body(root / "app/api/routes/supervisor.py", "create_supervisor_proposal")
    flush_lines = [node.lineno for node in ast.walk(function)
                   if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                   and isinstance(node.func.value, ast.Name) and node.func.value.id == "db"
                   and node.func.attr == "flush"]
    approval_call_lines = [node.lineno for node in ast.walk(function)
                           if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                           and node.func.id == "create_approval_request"]
    assert flush_lines and approval_call_lines
    assert min(flush_lines) < min(approval_call_lines)


def test_approval_http_errors_are_not_converted_to_generic_503():
    root = Path(__file__).resolve().parents[1]
    function = _function_body(root / "app/api/routes/supervisor.py", "create_supervisor_proposal")
    handlers = [node for node in ast.walk(function) if isinstance(node, ast.ExceptHandler)]
    http_handler = next(node for node in handlers
                        if isinstance(node.type, ast.Name) and node.type.id == "HTTPException")
    assert any(isinstance(node, ast.Raise) and node.exc is None for node in ast.walk(http_handler))


@pytest.mark.skipif(
    not PRIVATE_RUNNER.is_file(),
    reason="owner-only QA acceptance runner is intentionally excluded from published CI",
)
def test_checkpoint_probe_accepts_same_reserved_test_domains_as_qa_runner():
    root = Path(__file__).resolve().parents[1]
    tree = ast.parse(PRIVATE_RUNNER.read_text(encoding="utf-8-sig"))
    function = next(node for node in tree.body if isinstance(node, ast.FunctionDef)
                    and node.name == "is_reserved_test_email")
    namespace = {"QA_RESERVED_EMAIL_SUFFIXES": ("@example.com", "@example.invalid", "@invalid", "@localhost")}
    exec(compile(ast.Module(body=[function], type_ignores=[]), "qa_runner_helper", "exec"), namespace)
    is_reserved = namespace["is_reserved_test_email"]
    assert is_reserved("admin@example.com")
    assert is_reserved("admin@example.invalid")
    assert is_reserved("admin@resqnet.test")
    assert not is_reserved("admin@public.example")
