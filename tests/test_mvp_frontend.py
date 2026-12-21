from pathlib import Path
import sys

import pytest
from streamlit.testing.v1 import AppTest

FRONTEND = Path(__file__).resolve().parents[1] / "frontend"
if str(FRONTEND) not in sys.path:
    sys.path.append(str(FRONTEND))

import components.top_navigation as navigation
import services.api_client as api_client
import requests


def _mock_request_api(method, path, **kwargs):
    if path == "/users/me":
        return ({"id": 1, "role": "ADMIN", "is_active": True}, None)
    if path == "/documents/embedding-provider":
        return ({"provider": "NVIDIA", "model": "nvidia/nemotron-3.5-embed-1b",
                 "dimensions": 2048, "health": {"status": "CONFIGURED", "category": "CONFIGURED"}}, None)
    return ([], None) if method == "GET" else ({}, None)



def test_admin_page_renders_with_api_data(monkeypatch):
    monkeypatch.setattr(navigation, "render_top_navigation", lambda: None)
    monkeypatch.setattr(api_client, "request_api", _mock_request_api)
    monkeypatch.setattr(api_client, "get_collection", lambda path: ([], None))
    page = AppTest.from_file(str(FRONTEND / "pages" / "09_Admin_Management.py"))
    page.session_state["token"] = "test-token"
    page.session_state["user"] = {"role": "ADMIN"}
    page.run(timeout=15)
    assert not page.exception
    assert any("Citizens, volunteers and organizations" in title.value for title in page.title)


def test_document_page_renders_with_api_data(monkeypatch):
    monkeypatch.setattr(navigation, "render_top_navigation", lambda: None)
    monkeypatch.setattr(api_client, "request_api", _mock_request_api)
    monkeypatch.setattr(api_client, "get_collection", lambda path: ([], None))
    page = AppTest.from_file(str(FRONTEND / "pages" / "10_Documents_RAG.py"))
    page.session_state["token"] = "test-token"
    page.session_state["user"] = {"role": "ADMIN"}
    page.run()
    assert not page.exception
    assert any("Official knowledge base" in title.value for title in page.title)


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (requests.Timeout("private detail must not be logged"), "TIMEOUT"),
        (requests.ConnectTimeout("private detail must not be logged"), "TIMEOUT"),
        (requests.ConnectionError("private detail must not be logged"), "CONNECTION"),
        (requests.RequestException("private detail must not be logged"), "REQUEST_FAILURE"),
    ],
)
def test_transport_error_categories_are_sanitized(error, expected):
    assert api_client._transport_error_category(error) == expected
    assert "private detail" not in api_client._transport_error_category(error)
