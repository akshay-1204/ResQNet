from pathlib import Path

import streamlit as st

from components.top_navigation import render_top_navigation
from services.api_client import get_collection, request_api


st.set_page_config(page_title="Allocation Tracking | ResQNet", page_icon="🚚", layout="wide")
css = Path(__file__).resolve().parents[1] / "styles" / "dashboard.css"
if css.exists():
    st.markdown(f"<style>{css.read_text(encoding='utf-8')}</style>", unsafe_allow_html=True)
render_top_navigation()
role = str((st.session_state.get("user") or {}).get("role", "")).upper()
if not st.session_state.get("token") or role not in {"RELIEF_COORDINATOR", "ADMIN"}:
    st.error("Allocation tracking requires authorized staff access.")
    st.stop()

st.title("Relief Allocation Tracking")
st.caption("Only allocations matching a human-approved plan can be created by FastAPI.")
allocations, error = get_collection("/allocations/")
approvals, approvals_error = get_collection("/approvals/")
counts = {} if allocations is None else {status: sum(item.get("status") == status for item in allocations) for status in ("APPROVED", "IN_PROGRESS", "COMPLETED", "CANCELLED")}
for column, label, value in zip(st.columns(4), ["Approved", "In Progress", "Completed", "Cancelled"], [counts.get("APPROVED"), counts.get("IN_PROGRESS"), counts.get("COMPLETED"), counts.get("CANCELLED")]):
    with column: st.metric(label, "—" if value is None else value)
with st.expander("Create allocation from an approved plan"):
    if approvals_error:
        st.warning(approvals_error)
    else:
        eligible = [item for item in (approvals or []) if item.get("decision") == "APPROVED" and item.get("approval_type") == "ALLOCATION"]
        if not eligible:
            st.info("No approved allocation plan is ready to execute.")
        else:
            approval_options = {f"Approval #{item['id']} · Request #{item['request_id']}": item for item in eligible}
            chosen = approval_options[st.selectbox("Approved plan", list(approval_options))]
            st.json(chosen["proposed_plan"])
            if st.button("Create validated allocation", type="primary"):
                plan = chosen["proposed_plan"]
                payload = {"request_id": chosen["request_id"], "shelter_id": plan["shelter_id"], "volunteer_id": plan["volunteer_id"], "allocation_details": plan["allocation_details"]}
                _, create_error = request_api("POST", "/allocations/", payload=payload)
                if create_error: st.error(create_error)
                else:
                    st.success("Allocation created and resource reservations applied.")
                    st.rerun()
if error:
    st.warning(error)
elif not allocations:
    st.info("No allocations have been created.")
else:
    st.dataframe(allocations, hide_index=True, use_container_width=True)
    allocation_ids = [item["id"] for item in allocations]
    selected_id = st.selectbox("Allocation to update", allocation_ids)
    selected = next(item for item in allocations if item["id"] == selected_id)
    with st.expander("Allocation details", expanded=True):
        st.json(selected["allocation_details"])
        st.caption(f"Request #{selected['request_id']} · Approved by user #{selected['approved_by']}")
    transitions = {"APPROVED": ["IN_PROGRESS", "CANCELLED"], "IN_PROGRESS": ["COMPLETED", "CANCELLED"]}
    available = transitions.get(selected["status"], [])
    if available:
        next_status = st.selectbox("Next status", available)
        if st.button("Update allocation status", type="primary"):
            _, update_error = request_api("PATCH", f"/allocations/{selected_id}/status", payload={"status": next_status})
            if update_error: st.error(update_error)
            else:
                st.success("Allocation status updated.")
                st.rerun()
    else:
        st.info("This allocation is in a terminal state.")
