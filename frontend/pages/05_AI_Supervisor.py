from pathlib import Path

import streamlit as st

from components.top_navigation import render_top_navigation
from services.api_client import get_collection, request_api

st.set_page_config(page_title="AI Supervisor | ResQNet", page_icon="🤖", layout="wide")
css = Path(__file__).resolve().parents[1] / "styles" / "dashboard.css"
if css.exists(): st.markdown(f"<style>{css.read_text(encoding='utf-8')}</style>", unsafe_allow_html=True)
render_top_navigation()
role = str((st.session_state.get("user") or {}).get("role", "")).upper()
if not st.session_state.get("token") or role not in {"RELIEF_COORDINATOR", "ADMIN"}:
    st.error("AI Supervisor access requires an authorized staff account.")
    st.stop()

st.title("ResQNet AI Supervisor")
st.caption("Analyze a request or prepare a new recommendation for human review. No allocation is made until an authorized person approves it.")
requests, requests_error = get_collection("/relief-requests/")
runs, runs_error = get_collection("/agent-runs/")
c1, c2, c3 = st.columns(3)
c1.metric("Relief Requests", "—" if requests is None else len(requests))
c2.metric("Recorded Agent Runs", "—" if runs is None else len(runs))
c3.metric("Automatic Allocations", "0")
analysis_tab, result_tab, activity_tab = st.tabs(["Analyze Request", "Recommendation", "Agent Activity"])
with analysis_tab:
    if requests_error:
        st.warning(requests_error)
    elif not requests:
        st.info("There are no relief requests to analyze.")
    else:
        options = {f"Request #{item['id']} · {item['priority']} · {item['status']}": item["id"] for item in requests}
        selected = options[st.selectbox("Relief request", list(options))]
        with st.form("supervisor_analysis"):
            quantities_text = st.text_input("Requested inventory quantities (optional)", help="Use comma-separated inventory_id:quantity pairs, for example 12:5,18:2.")
            policy_document = st.number_input("Policy document ID (optional)", min_value=0, step=1)
            policy_question = st.text_input("Policy question (required only with a document)")
            reviewer_id = st.number_input("Reviewer user ID (optional; 0 allows any authorized reviewer)", min_value=0, step=1)
            review_timeout_hours = st.number_input("Review deadline in hours", min_value=1, max_value=168, value=24)
            vehicle_id = st.number_input("Vehicle ID for review (optional; 0 for none)", min_value=0, step=1)
            submitted = st.form_submit_button("Run read-only analysis", type="primary")
            prepare = st.form_submit_button("Analyze and prepare approval")
        if submitted or prepare:
            quantities = {}
            try:
                for pair in filter(None, (part.strip() for part in quantities_text.split(","))):
                    inventory_id, quantity = pair.split(":", 1)
                    quantities[int(inventory_id)] = int(quantity)
            except ValueError:
                st.error("Use inventory_id:quantity pairs with positive integer values.")
            else:
                payload = {"request_id": selected, "requested_quantities": quantities}
                if prepare:
                    payload["reviewer_id"] = int(reviewer_id) or None
                    payload["review_timeout_hours"] = int(review_timeout_hours)
                    payload["vehicle_id"] = int(vehicle_id) or None
                if policy_document:
                    payload["policy_document_id"] = int(policy_document)
                    payload["policy_question"] = policy_question.strip()
                path = "/ai/supervisor/proposals" if prepare else "/ai/supervisor/analyze"
                result, error = request_api("POST", path, payload=payload, timeout=60)
                if error: st.error(error)
                elif prepare:
                    st.session_state["supervisor_proposal"] = result
                    st.success("Recommendation saved for human review. Open Human Approvals to review it.")
                    st.json(result)
                    workflow, workflow_error = request_api("GET", f"/approvals/{result['id']}/workflow")
                    if workflow_error:
                        st.warning(workflow_error)
                    elif isinstance(workflow, dict):
                        st.write(f"Workflow state: {workflow.get('status', 'Unknown')}")
                else:
                    st.session_state["supervisor_result"] = result
                    st.success("Analysis completed. Review it before preparing an approval request.")
with result_tab:
    result = st.session_state.get("supervisor_result")
    if not result:
        st.info("Run an analysis to view a verified Supervisor response.")
    else:
        st.warning("This recommendation is not an approval and has not reserved inventory.")
        st.json(result)
        allocation = result.get("allocation") if isinstance(result, dict) else None
        if allocation:
            st.caption("Use the Human Approval Center to review a separately persisted approval request. Do not copy or edit AI output into an allocation directly.")
with activity_tab:
    if runs_error: st.warning(runs_error)
    elif not runs: st.info("No agent runs have been recorded.")
    else: st.dataframe(runs, hide_index=True, use_container_width=True)
