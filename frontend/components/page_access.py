"""Refresh-safe authentication checks for directly opened Streamlit pages."""
from __future__ import annotations

from collections.abc import Iterable

import streamlit as st

from services.api_client import clear_private_session, request_api


def require_page_user(allowed_roles: Iterable[str], *, portal_hint: str | None = None) -> dict:
    """Resolve the current account through FastAPI before any protected page renders.

    Streamlit can execute a registered page directly after browser refresh, without
    executing the `app.py` page first. Revalidate the bearer session and role here
    so protected content never relies only on stale page-local state.
    """
    allowed = {str(role).upper() for role in allowed_roles}
    token = st.session_state.get("access_token") or st.session_state.get("token")
    if not token:
        home_page = st.session_state.get("_resqnet_home_page")
        clear_private_session()
        if portal_hint in {"Citizen", "Volunteer", "NGO", "Administrator"}:
            st.session_state["selected_portal"] = portal_hint
        st.info("Your sign-in session is unavailable. Sign in again to continue.")
        if home_page is not None:
            st.switch_page(home_page)
        st.stop()

    user, error = request_api("GET", "/users/me")
    if error or not isinstance(user, dict):
        if error and ("401" in error or "session" in error.casefold() or "sign in" in error.casefold()):
            home_page = st.session_state.get("_resqnet_home_page")
            clear_private_session()
            if portal_hint in {"Citizen", "Volunteer", "NGO", "Administrator"}:
                st.session_state["selected_portal"] = portal_hint
            st.info("Your sign-in session ended. Sign in again to continue.")
            if home_page is not None:
                st.switch_page(home_page)
            st.stop()
        st.warning("ResQNet could not verify your session right now. Your account remains signed in; retry when the service is available.")
        if st.button("Retry session check"):
            st.rerun()
        st.stop()

    st.session_state["user"] = user
    st.session_state["authenticated_user_id"] = user.get("id")

    role = str(user.get("role", "")).upper()
    if role not in allowed:
        st.error("This page is not available to your account.")
        st.stop()
    return user
