from pathlib import Path

import streamlit as st

from components.top_navigation import render_top_navigation
from services.api_client import get_collection, request_api


st.set_page_config(page_title="Human Approvals | ResQNet", page_icon="✅", layout="wide")
css = Path(__file__).resolve().parents[1] / "styles" / "dashboard.css"
if css.exists():
    st.markdown(f"<style>{css.read_text(encoding='utf-8')}</style>", unsafe_allow_html=True)
render_top_navigation()

role = str((st.session_state.get("user") or {}).get("role", "")).upper()
if not st.session_state.get("token") or role not in {"RELIEF_COORDINATOR", "ADMIN"}:
    st.error("Authorized relief staff login required.")
    st.stop()

st.title("Human Approval Center")
st.caption("AI recommendations are advisory. A human decision is required before an allocation can be created.")
pending, pending_error = get_collection("/approvals/pending")
all_approvals, all_error = get_collection("/approvals/")
total = None if all_approvals is None else len(all_approvals)
approved = None if all_approvals is None else sum(item.get("decision") == "APPROVED" for item in all_approvals)
rejected = None if all_approvals is None else sum(item.get("decision") == "REJECTED" for item in all_approvals)
c1, c2, c3, c4 = st.columns(4)
c1.metric("Pending", "—" if pending is None else len(pending))
c2.metric("Approved", "—" if approved is None else approved)
c3.metric("Rejected", "—" if rejected is None else rejected)
c4.metric("All Decisions", "—" if total is None else total)

pending_tab, history_tab, safeguards_tab, email_tab = st.tabs(["Pending Decisions", "Decision History", "Safeguards", "Email Queue"])
with pending_tab:
    if pending_error:
        st.warning(pending_error)
    elif not pending:
        st.success("No approval requests are awaiting a decision.")
    else:
        for approval in pending:
            with st.expander(f"Approval #{approval['id']} · Request #{approval['request_id']} · {approval['approval_type']}"):
                st.caption(f"Workflow: {approval['workflow_id']} · Submitted: {approval.get('created_at', '')}")
                workflow, workflow_error = request_api("GET", f"/approvals/{approval['id']}/workflow")
                if workflow_error:
                    st.warning(f"Workflow state unavailable: {workflow_error}")
                elif isinstance(workflow, dict):
                    st.write(f"**Workflow state:** {workflow.get('status', 'Unknown')}")
                    if workflow.get("expires_at"):
                        st.caption(f"Review deadline: {workflow['expires_at']} · Assigned reviewer: {workflow.get('reviewer_id') or 'Any authorized reviewer'}")
                        if st.button("Expire if past deadline", key=f"expire_{approval['id']}"):
                            _, expiry_error = request_api("POST", f"/approvals/{approval['id']}/expire")
                            if expiry_error:
                                st.error(expiry_error)
                            else:
                                st.rerun()
                    if workflow.get("status") == "NOT_STARTED":
                        st.warning("This older proposal needs its workflow restored before review.")
                        if st.button("Restore workflow", key=f"restore_{approval['id']}"):
                            _, restore_error = request_api("POST", f"/approvals/{approval['id']}/workflow/start")
                            if restore_error:
                                st.error(restore_error)
                            else:
                                st.rerun()
                    if workflow.get("status") == "NOT_STARTED":
                        st.warning("This older proposal needs its saved recommendation checked before review.")
                        if st.button("Restore review workflow", key=f"restore_{approval['id']}"):
                            _, restore_error = request_api("POST", f"/approvals/{approval['id']}/workflow/start")
                            if restore_error: st.error(restore_error)
                            else: st.rerun()
                st.json(approval["proposed_plan"])
                with st.form(f"decision_{approval['id']}"):
                    decision_label = st.radio("Human decision", ["Approve", "Reject"], horizontal=True)
                    remarks = st.text_area("Decision reason", key=f"remarks_{approval['id']}", max_chars=2000)
                    submitted = st.form_submit_button("Record decision", use_container_width=True, disabled=bool(workflow_error) or (isinstance(workflow, dict) and workflow.get("status") not in {"AWAITING_APPROVAL", "NOT_MANAGED"}))
                if submitted:
                    decision = "APPROVED" if decision_label == "Approve" else "REJECTED"
                    _, error = request_api("PATCH", f"/approvals/{approval['id']}/decision", payload={"decision": decision, "remarks": remarks.strip() or None})
                    if error:
                        st.error(error)
                    else:
                        st.success(f"Approval #{approval['id']} recorded as {decision}.")
                        st.rerun()
with history_tab:
    if all_error:
        st.warning(all_error)
    elif not all_approvals:
        st.info("No approval requests have been created.")
    else:
        st.dataframe(all_approvals, hide_index=True, use_container_width=True)
        selected_id = st.selectbox("Inspect workflow state", [item["id"] for item in all_approvals])
        workflow, workflow_error = request_api("GET", f"/approvals/{selected_id}/workflow")
        if workflow_error:
            st.warning(workflow_error)
        elif isinstance(workflow, dict):
            st.write(f"Workflow state: {workflow.get('status', 'Unknown')}")
with safeguards_tab:
    st.success("Only coordinators and administrators can decide an approval request.")
    st.info("The backend rejects duplicate decisions and only moves a relief request to APPROVED for a valid allocation approval.")
    st.warning("Recording approval does not itself reserve inventory or create an allocation. That is a separate validated step.")
with email_tab:
    email_notice = st.session_state.pop("email_dispatch_notice", None)
    if email_notice:
        level, message = email_notice
        (st.error if level == "error" else st.success)(message)
    if role != "ADMIN":
        st.info("Only administrators can dispatch queued emails.")
    else:
        notifications, notification_error = get_collection("/notifications/")
        if notification_error:
            st.warning(notification_error)
        else:
            queued = [item for item in (notifications or []) if item.get("email_status") in {"PENDING", "FAILED"}]
            if not queued:
                st.info("No pending or failed emails in the latest notification records.")
            for item in queued:
                with st.container(border=True):
                    st.write(f"Notification #{item['id']} · {item['title']} · {item['email_status']}")
                    retry = item["email_status"] == "FAILED"
                    if st.button("Retry email" if retry else "Send email", key=f"dispatch_email_{item['id']}"):
                        suffix = "?retry_failed=true" if retry else ""
                        result, dispatch_error = request_api("POST", f"/notifications/{item['id']}/email/dispatch{suffix}", timeout=30)
                        if dispatch_error:
                            st.error(dispatch_error)
                        elif result.get("email_status") == "FAILED":
                            st.session_state["email_dispatch_notice"] = ("error", "SMTP submission failed. Check the email settings before retrying.")
                            st.rerun()
                        else:
                            st.session_state["email_dispatch_notice"] = ("success", "Email submitted to the SMTP server.")
                            st.rerun()
