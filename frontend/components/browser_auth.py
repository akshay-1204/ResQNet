"""Browser-managed HttpOnly refresh-cookie bridge for Streamlit."""
from __future__ import annotations

import os
from pathlib import Path

import streamlit.components.v1 as components
from services.api_client import API_BASE

_browser_auth_component = components.declare_component(
    "resqnet_browser_auth_v1",
    path=str(Path(__file__).parent / "browser_auth_widget"),
)
_PORTAL_KEYS = {
    "citizen": "citizen",
    "volunteer": "volunteer",
    "ngo": "ngo",
    "admin": "admin",
    "administrator": "admin",
}


def account_changed(previous_user_id, restored_user_id) -> bool:
    """Whether a verified restore belongs to a different signed-in account."""
    return (
        previous_user_id is not None
        and restored_user_id is not None
        and str(previous_user_id) != str(restored_user_id)
    )


def browser_auth(
    mode: str,
    *,
    portal: str | None = None,
    expires_in: int | None = None,
    key: str,
):
    """Render the small browser bridge; never pass refresh credentials to it.

    The iframe reads only a non-secret per-tab portal hint from sessionStorage.
    Access tokens are returned transiently to Streamlit's server session. The
    refresh credential is sent only as an HttpOnly cookie by the browser.
    """
    api_base = (os.getenv("RESQNET_BROWSER_API_URL") or API_BASE).rstrip("/")
    return _browser_auth_component(
        mode=mode,
        portal=_PORTAL_KEYS.get((portal or "").lower(), ""),
        expires_in=expires_in,
        api_base=api_base,
        key=key,
        default=None,
        height=(260 if portal == "Administrator" else 190) if mode == "login" else 1,
    )
