"""Second-step confirmation for consequential administrator review actions."""
from __future__ import annotations

import streamlit as st

from services.api_client import request_api


PENDING_KEY = "_pending_admin_review_decision"


def queue_review_decision(endpoint: str, payload: dict, *, subject: str, decision: str) -> None:
    st.session_state[PENDING_KEY] = {
        "endpoint": endpoint,
        "payload": payload,
        "subject": subject,
        "decision": decision,
    }


def render_review_confirmation() -> bool:
    pending = st.session_state.get(PENDING_KEY)
    if not isinstance(pending, dict):
        return False

    @st.dialog("Confirm administrator review")
    def _dialog() -> None:
        st.write(f"Record **{pending['subject']}** as **{pending['decision'].replace('_', ' ').title()}**?")
        reason = pending.get("payload", {}).get("remarks")
        if reason:
            st.caption(f"Recorded reason: {reason}")
        confirm, cancel = st.columns(2)
        if confirm.button("Confirm decision", type="primary", width="stretch"):
            _, error = request_api("PATCH", pending["endpoint"], payload=pending["payload"])
            if error:
                st.error(error)
            else:
                st.session_state.pop(PENDING_KEY, None)
                st.session_state["_admin_review_flash"] = "Review decision saved. The current status and audit history have been refreshed."
                st.rerun()
        if cancel.button("Cancel", width="stretch"):
            st.session_state.pop(PENDING_KEY, None)
            st.rerun()

    _dialog()
    return True
