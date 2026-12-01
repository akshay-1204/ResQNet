"""Small shared HTTP client for the Streamlit application."""

import os
from typing import Any

import requests
import streamlit as st


API_BASE = os.getenv("RESQNET_API_URL", "http://127.0.0.1:8000").rstrip("/")


def api_error(response: requests.Response) -> str:
    """Return a safe, user-facing FastAPI error message."""
    try:
        detail = response.json().get("detail")
    except ValueError:
        detail = None
    if isinstance(detail, str):
        return detail[:300]
    return f"Request failed (HTTP {response.status_code})."


def request_api(
    method: str,
    path: str,
    *,
    payload: dict[str, Any] | None = None,
    form_data: dict[str, Any] | None = None,
    files: dict[str, Any] | None = None,
    timeout: int = 15,
) -> tuple[Any | None, str | None]:
    """Call the backend with the session JWT and normalize common errors."""
    token = st.session_state.get("token")
    if not token:
        return None, "Please sign in first."
    try:
        response = requests.request(
            method,
            f"{API_BASE}{path}",
            headers={"Authorization": f"Bearer {token}"},
            json=payload,
            data=form_data,
            files=files,
            timeout=timeout,
        )
    except requests.RequestException:
        return None, "Backend unavailable or request timed out."
    if response.status_code == 401:
        st.session_state.token = None
        st.session_state.user = None
        return None, "Your session has expired. Please sign in again."
    if not response.ok:
        return None, api_error(response)
    if response.status_code == 204 or not response.content:
        return {}, None
    try:
        return response.json(), None
    except ValueError:
        return None, "Backend returned an invalid response."


def get_collection(path: str) -> tuple[list[dict[str, Any]] | None, str | None]:
    """Fetch an endpoint that is expected to return a JSON list."""
    payload, error = request_api("GET", path)
    if error:
        return None, error
    if not isinstance(payload, list):
        return None, "Unexpected API response format."
    return payload, None
