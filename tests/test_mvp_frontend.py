from pathlib import Path
import sys

from streamlit.testing.v1 import AppTest

FRONTEND = Path(__file__).resolve().parents[1] / "frontend"
if str(FRONTEND) not in sys.path:
    sys.path.append(str(FRONTEND))

import components.top_navigation as navigation
import services.api_client as api_client


def test_admin_page_renders_with_api_data(monkeypatch):
    monkeypatch.setattr(navigation, "render_top_navigation", lambda: None)
    monkeypatch.setattr(
        api_client,
        "request_api",
        lambda method, path, **kwargs: (
            {"id": 101, "role": "ADMIN", "full_name": "Synthetic Admin"}, None
        ) if method == "GET" and path == "/users/me" else (None, "not requested"),
    )
    monkeypatch.setattr(api_client, "get_collection", lambda path: ([], None))
    page = AppTest.from_file(str(FRONTEND / "pages" / "09_Admin_Management.py"))
    page.session_state["token"] = "test-token"
    page.session_state["user"] = {"role": "ADMIN"}
    page.run(timeout=15)
    assert not page.exception
    assert any("Citizens, volunteers and organizations" in title.value for title in page.title)


def test_document_page_renders_with_api_data(monkeypatch):
    monkeypatch.setattr(navigation, "render_top_navigation", lambda: None)
    monkeypatch.setattr(
        api_client,
        "request_api",
        lambda method, path, **kwargs: (
            {"id": 101, "role": "ADMIN", "full_name": "Synthetic Admin"}, None
        ) if method == "GET" and path == "/users/me" else (None, "not requested"),
    )
    monkeypatch.setattr(api_client, "get_collection", lambda path: ([], None))
    page = AppTest.from_file(str(FRONTEND / "pages" / "10_Documents_RAG.py"))
    page.session_state["token"] = "test-token"
    page.session_state["user"] = {"role": "ADMIN"}
    page.run()
    assert not page.exception
    assert any("Official knowledge base" in title.value for title in page.title)
