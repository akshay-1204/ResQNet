"""Shared authenticated header with server-confirmed account identity."""
from pathlib import Path
from html import escape

import streamlit as st


def _brand_markup(role: str, user: dict) -> str:
    """Build the small brand header without trusting profile/API text as HTML."""
    label = escape(str(role).replace("_", " ").title())
    name = escape(str(user.get("full_name") or "Account"))
    reference = escape(str(user.get("public_reference_id") or "Reference unavailable"))
    return f"<div class='rq-brand'>🛟 ResQ<span>Net</span><small>{label} · {name} · {reference}</small></div>"


def render_top_navigation(*, verify_backend: bool = True, show_logout: bool = True) -> None:
    style_path = Path(__file__).resolve().parents[1] / "styles" / "dashboard.css"
    if style_path.exists():
        st.markdown(f"<style>{style_path.read_text(encoding='utf-8')}</style>", unsafe_allow_html=True)
    if not (st.session_state.get("access_token") or st.session_state.get("token")):
        return
    if verify_backend:
        from services.api_client import request_api
        profile, error = request_api("GET", "/users/me")
        if error or not isinstance(profile, dict):
            st.error("Your session is no longer valid. Return to the ResQNet home page and sign in again.")
            st.stop()
        st.session_state["user"] = profile
    user = st.session_state.get("user") or {}
    role = str(user.get("role", "")).upper()
    role = "NGO" if role == "ORGANIZATION" else role
    if role not in {"CITIZEN", "VOLUNTEER", "NGO", "ADMIN", "RELIEF_COORDINATOR"}:
        st.error("This account has no configured portal access.")
        st.stop()
    st.markdown(_brand_markup(role, user), unsafe_allow_html=True)
    if show_logout and st.sidebar.button("Sign out", key="global_sign_out", width="stretch"):
        import requests
        from components.auth_navigation import return_to_portal_sign_in
        from services.api_client import API_BASE, clear_private_session
        token = st.session_state.get("access_token") or st.session_state.get("token")
        if token:
            try:
                requests.post(f"{API_BASE}/auth/logout", headers={"Authorization": f"Bearer {token}"}, timeout=6)
            except requests.RequestException:
                pass
        clear_private_session()
        portal = {"CITIZEN": "Citizen", "VOLUNTEER": "Volunteer", "NGO": "NGO", "ADMIN": "Administrator"}.get(role)
        if portal:
            return_to_portal_sign_in(st.session_state, portal)
        st.rerun()
