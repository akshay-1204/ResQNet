from pathlib import Path

import streamlit as st
from components.presentation import render_record_details, render_record_table

from components.top_navigation import render_top_navigation
from services.api_client import get_collection, request_api
from components.page_access import require_page_user


st.set_page_config(page_title="Human Approvals | ResQNet", page_icon="✅", layout="wide")
css = Path(__file__).resolve().parents[1] / "styles" / "dashboard.css"
if css.exists():
    st.markdown(f"<style>{css.read_text(encoding='utf-8')}</style>", unsafe_allow_html=True)
user = require_page_user({"RELIEF_COORDINATOR", "ADMIN"}, portal_hint="Administrator")
role = str(user.get("role", "")).upper()
render_top_navigation()

st.title("Human Approval Center")
st.caption("AI recommendations are advisory. An approved managed proposal resumes its persistent workflow and transactionally creates the validated allocation and applicable reservations and assignments. Dispatch remains a separate Administrator action.")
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
                render_record_details(approval["proposed_plan"], title="Proposed plan")
                snapshot = approval.get("proposed_plan", {}).get("review_snapshot", {})
                location_snapshot = snapshot.get("location", {}) if isinstance(snapshot, dict) else {}
                uncertain_location = bool(location_snapshot.get("location_uncertain")) if isinstance(location_snapshot, dict) else False
                uncertainty_acknowledged = False
                if uncertain_location:
                    st.warning("The proposal uses a location classification marked uncertain. Review the stored accuracy and zone context and the current eligibility checks before deciding. Uncertainty alone does not automatically reject an otherwise eligible request.")
                with st.form(f"decision_{approval['id']}"):
                    if uncertain_location:
                        uncertainty_acknowledged = st.checkbox(
                            "I reviewed the incident location uncertainty and current classification",
                            key=f"location_uncertainty_ack_{approval['id']}",
                        )
                    decision_label = st.radio("Human decision", ["Approve", "Reject", "Request revision"], horizontal=True)
                    remarks = st.text_area("Decision reason", key=f"remarks_{approval['id']}", max_chars=2000)
                    workflow_unavailable = bool(workflow_error) or (isinstance(workflow, dict) and workflow.get("status") not in {"AWAITING_APPROVAL", "NOT_MANAGED"})
                    missing_location_ack = uncertain_location and decision_label == "Approve" and not uncertainty_acknowledged
                    submitted = st.form_submit_button("Record human decision", width="stretch", type="primary", disabled=workflow_unavailable or missing_location_ack)
                if submitted:
                    decision = {"Approve": "APPROVED", "Reject": "REJECTED", "Request revision": "REQUEST_REVISION"}[decision_label]
                    if decision in {"REJECTED", "REQUEST_REVISION"} and not remarks.strip():
                        st.error("A written reason is required for rejection or revision.")
                        continue
                    _, error = request_api("PATCH", f"/approvals/{approval['id']}/decision", payload={"decision": decision, "remarks": remarks.strip() or None, "location_uncertainty_acknowledged": bool(uncertainty_acknowledged)})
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
        render_record_table(all_approvals)
        selected_id = st.selectbox("Inspect workflow state", [item["id"] for item in all_approvals])
        workflow, workflow_error = request_api("GET", f"/approvals/{selected_id}/workflow")
        if workflow_error:
            st.warning(workflow_error)
        elif isinstance(workflow, dict):
            st.write(f"Workflow state: {workflow.get('status', 'Unknown')}")
with safeguards_tab:
    st.success("Only coordinators and administrators can decide an approval request.")
    st.info("The backend rejects duplicate decisions and only moves a relief request to APPROVED for a valid allocation approval.")
    st.info("For managed Supervisor proposals, approval resumes the persistent workflow. It revalidates the approved plan and commits its allocation, reservations and assignment records transactionally. Dispatch is not part of approval and requires a separate Administrator action.")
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
