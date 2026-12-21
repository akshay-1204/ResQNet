from __future__ import annotations

import ast
import logging
from pathlib import Path

from frontend.components import safe_page_errors


def test_page_render_failure_does_not_expose_exception_text(monkeypatch, caplog):
    shown = []
    monkeypatch.setattr(safe_page_errors.st, "error", shown.append)

    class BrokenNavigation:
        def run(self):
            raise RuntimeError("sensitive synthetic exception content")

    with caplog.at_level(logging.ERROR, logger="resqnet.frontend"):
        safe_page_errors.run_navigation_safely(BrokenNavigation())

    assert len(shown) == 1
    assert "sensitive synthetic exception content" not in shown[0]
    assert "verify its status before retrying" in shown[0]
    assert "UI_RENDER_FAILURE" in caplog.text
    assert "sensitive synthetic exception content" not in caplog.text


def test_admin_management_renders_shared_confirmation_once_after_all_tabs():
    source = (Path(__file__).resolve().parents[1] / "frontend" / "components" / "admin_management.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    target = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "render_admin_management")
    calls = [node for node in ast.walk(target) if isinstance(node, ast.Call)
             and isinstance(node.func, ast.Name) and node.func.id == "render_review_confirmation"]
    assert len(calls) == 1
    assert calls[0].lineno > max(node.lineno for node in target.body if isinstance(node, ast.With))
