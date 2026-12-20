from pathlib import Path

import streamlit as st
from components.presentation import render_record_details

from components.top_navigation import render_top_navigation
from services.api_client import get_collection, request_api
from components.page_access import require_page_user


st.set_page_config(page_title="Allocation Tracking | ResQNet", page_icon="🚚", layout="wide")
css = Path(__file__).resolve().parents[1] / "styles" / "dashboard.css"
if css.exists():
    st.markdown(f"<style>{css.read_text(encoding='utf-8')}</style>", unsafe_allow_html=True)
user = require_page_user({"RELIEF_COORDINATOR", "ADMIN", "VOLUNTEER"}, portal_hint="Volunteer")
role = str(user.get("role", "")).upper()
render_top_navigation()

if role == "VOLUNTEER":
    st.title("My Assignments")
    st.caption("Only assignments made to your volunteer profile are shown.")
    assignments, error = get_collection("/allocations/me")
    if error:
        st.warning(error)
    elif not assignments:
        st.info("You do not have any assignments yet.")
    else:
        for assignment in assignments:
            with st.container(border=True):
                st.subheader(f"Assignment #{assignment['id']} · {assignment['status']}")
                st.write(f"Location: {assignment['location']}")
                st.write(assignment["description"])
                st.caption(f"People affected: {assignment['people_count']} · Request #{assignment['request_id']}")
    st.stop()


st.title("Relief Allocation Tracking")
st.caption("A managed human approval executes the approved allocation and applicable reservations and assignments. Dispatch remains a separate Administrator action; delivery and completion use assignment workflows.")
allocations, error = get_collection("/allocations/")
approvals, approvals_error = get_collection("/approvals/")
counts = None if allocations is None else {status: sum(item.get("status") == status for item in allocations) for status in ("APPROVED", "IN_PROGRESS", "COMPLETED", "CANCELLED")}
for column, label, value in zip(st.columns(4), ["Approved", "In Progress", "Completed", "Cancelled"], [None if counts is None else counts.get("APPROVED"), None if counts is None else counts.get("IN_PROGRESS"), None if counts is None else counts.get("COMPLETED"), None if counts is None else counts.get("CANCELLED")]):
    with column: st.metric(label, "—" if value is None else value)
with st.expander("Create allocation from an approved plan"):
    if approvals_error:
        st.warning(approvals_error)
    else:
        executed_approval_ids = {item.get("approval_request_id") for item in (allocations or []) if item.get("approval_request_id") is not None}
        already_executed = [item for item in (approvals or []) if item.get("decision") == "APPROVED" and item.get("approval_type") == "ALLOCATION" and item.get("id") in executed_approval_ids]
        if already_executed:
            st.info("Managed approvals already execute their approved plans. Review the allocation reference and execution statuses below; no second allocation is needed.")
        eligible = [item for item in (approvals or []) if item.get("decision") == "APPROVED" and item.get("approval_type") == "ALLOCATION" and item.get("id") not in executed_approval_ids]
        if not eligible:
            st.info("No approved proposal is awaiting allocation recovery.")
        else:
            approval_options = {f"Approval #{item['id']} · Request #{item['request_id']}": item for item in eligible}
            chosen = approval_options[st.selectbox("Approved plan", list(approval_options))]
            render_record_details(chosen["proposed_plan"], title="Approved plan")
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
    st.dataframe([{
        "Allocation reference": item.get("public_reference_id"),
        "Request reference": item.get("request_reference_id"),
        "Allocation status": item.get("status"),
        "Dispatch status": item.get("dispatch_status"),
        "Reservation statuses": "; ".join(f"{row.get('status')} · {row.get('quantity')} units" for row in item.get("reservation_statuses", [])) or "None",
        "Assignment statuses": "; ".join(f"{row.get('public_reference_id')}: {row.get('status')}" for row in item.get("assignment_statuses", [])) or "None",
    } for item in allocations], hide_index=True, width="stretch")
    allocation_options = {item.get("public_reference_id") or f"Allocation #{item['id']}": item for item in allocations}
    selected_reference = st.selectbox("Allocation to update", list(allocation_options))
    selected = allocation_options[selected_reference]
    selected_id = selected["id"]
    with st.expander("Allocation details", expanded=True):
        render_record_details(selected["allocation_details"], title="Approved allocation items")
        st.caption(f"Allocation {selected.get('public_reference_id', selected_reference)} · Request {selected.get('request_reference_id', 'reference available in request tracking')} · Dispatch {selected.get('dispatch_status', 'Unknown')}")
        for reservation in selected.get("reservation_statuses", []):
            st.write(f"Reservation: {reservation.get('status')} · quantity {reservation.get('quantity')} · dispatched {reservation.get('dispatched_quantity')} · delivered {reservation.get('distributed_quantity')}")
        for assignment in selected.get("assignment_statuses", []):
            st.write(f"Assignment {assignment.get('public_reference_id')}: {assignment.get('status')}")
    if selected["status"] == "APPROVED":
        if role == "ADMIN":
            st.warning("Dispatch notifies the assigned responder and starts field execution. Confirm that the current human approval and operational conditions are still valid.")
            confirm_dispatch = st.checkbox("I authorize dispatch of this approved allocation", key=f"confirm_dispatch_{selected_id}")
            if st.button("Dispatch approved allocation", type="primary", disabled=not confirm_dispatch):
                result, dispatch_error = request_api("POST", f"/allocations/{selected_id}/dispatch")
                if dispatch_error: st.error(dispatch_error)
                else:
                    st.success(f"Dispatch recorded · {result.get('allocation_reference', '')}")
                    st.rerun()
        else:
            st.info("Only an administrator can dispatch an approved allocation.")
        if st.checkbox("Show cancellation control", key=f"show_cancel_{selected_id}"):
            st.warning("Cancellation releases reservations and changes the associated request state. Use only when authorized.")
            if st.button("Cancel approved allocation", key=f"cancel_allocation_{selected_id}"):
                _, cancel_error = request_api("PATCH", f"/allocations/{selected_id}/status", payload={"status": "CANCELLED"})
                if cancel_error: st.error(cancel_error)
                else:
                    st.success("Approved allocation cancelled.")
                    st.rerun()
    else:
        st.info("Progress, verified delivery and completion are controlled through assignment operations; this screen does not offer generic status transitions.")
