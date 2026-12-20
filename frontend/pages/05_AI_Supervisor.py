from pathlib import Path
import re

import streamlit as st
from components.presentation import render_record_details, render_record_table

from components.top_navigation import render_top_navigation
from services.api_client import get_collection, request_api
from components.page_access import require_page_user

st.set_page_config(page_title="AI Supervisor | ResQNet", page_icon="🤖", layout="wide")
css = Path(__file__).resolve().parents[1] / "styles" / "dashboard.css"
if css.exists(): st.markdown(f"<style>{css.read_text(encoding='utf-8')}</style>", unsafe_allow_html=True)
user = require_page_user({"RELIEF_COORDINATOR", "ADMIN"}, portal_hint="Administrator")
role = str(user.get("role", "")).upper()
render_top_navigation()

st.title("ResQNet AI Supervisor")
st.caption("Submission does not start agents automatically. Read-only analysis returns advisory results only. Analyze and prepare approval creates a persistent human-review proposal; approval then executes its validated allocation plan transactionally, while dispatch remains separate.")
requests, requests_error = get_collection("/relief-requests/")
runs, runs_error = get_collection("/agent-runs/")
c1, c2 = st.columns(2)
c1.metric("Relief Requests", "—" if requests is None else len(requests))
c2.metric("Recorded Agent Runs", "—" if runs is None else len(runs))
analysis_tab, result_tab, activity_tab = st.tabs(["Analyze Request", "Recommendation", "Agent Activity"])


def render_supervisor_result(result: dict, *, title: str = "Agent analysis") -> None:
    if not isinstance(result, dict):
        st.info("No structured analysis result is available.")
        return
    st.subheader(title)
    if result.get("recommendation_summary"):
        st.write(result["recommendation_summary"])
    executed = list(result.get("executed_agents") or [])
    if isinstance(result.get("intake"), dict) and "INTAKE" not in executed:
        executed.insert(0, "INTAKE")
    skipped = result.get("skipped_agents") or {}
    st.write("**Executed agents:** " + (", ".join(executed) if executed else "Not recorded"))
    if skipped:
        st.write("**Skipped agents:**")
        for name, reason in skipped.items():
            st.write(f"- {name}: {reason}")
    location = result.get("location") or {}
    if location:
        st.write("**Location and eligibility**")
        st.write(f"Classification: {location.get('current_zone', location.get('submitted_zone', 'UNKNOWN'))} · Eligibility: {location.get('eligibility_status', 'Not available')}")
        st.write(f"Uncertain: {'Yes' if location.get('location_uncertain') else 'No'} · Reason: {location.get('eligibility_reason', 'Not provided')}")
    resource = result.get("resource") or {}
    recommendations = resource.get("recommended_resources") or []
    st.write("**Resource findings**")
    if recommendations:
        st.dataframe([{
            "Resource": item.get("resource_name"), "Category": item.get("category"),
            "Available": item.get("available_quantity"), "Requested": item.get("requested_quantity"),
            "Shortage": item.get("shortage_quantity"), "Unit": item.get("unit"),
            "Reason": item.get("reason"),
        } for item in recommendations], hide_index=True, width="stretch")
    else:
        st.info("No eligible inventory recommendation was returned.")
    ngo_candidates = resource.get("ngo_candidates") or []
    st.write("**NGO offer eligibility**")
    if ngo_candidates:
        st.dataframe([{
            "Offer type": item.get("kind"),
            "NGO reference": item.get("organization_reference"),
            "Resource": item.get("resource"),
            "Category": item.get("category"),
            "Available": item.get("available_quantity"),
            "Unit": item.get("unit"),
            "Eligibility checks": ", ".join(item.get("reasons") or []),
            "Limitations": "; ".join(item.get("limitations") or []),
        } for item in ngo_candidates if isinstance(item, dict)], hide_index=True, width="stretch")
    else:
        st.info(
            "No verified, operationally eligible NGO offer matched this request's "
            "disaster, area, category, availability window, and stock checks."
        )
    allocation = result.get("allocation") or {}
    shortages = list(resource.get("shortages") or [])
    # The Resource Agent owns availability checks; Allocation can additionally
    # resolve a persisted category quantity against that result. Merge both so
    # the UI does not hide the quantified allocation shortage behind a generic
    # category-level unavailable row.
    allocation_shortages = allocation.get("unfulfilled_requirements") or []
    seen_shortages = {
        (item.get("category"), item.get("requested_quantity"), item.get("unit"))
        for item in shortages if isinstance(item, dict)
    }
    for item in allocation_shortages:
        if not isinstance(item, dict):
            continue
        key = (item.get("category"), item.get("requested_quantity"), item.get("unit"))
        if item.get("category") and key not in seen_shortages:
            shortages.append(item)
            seen_shortages.add(key)
    if shortages:
        st.write("**Shortages / unfulfilled requirements**")
        shortage_rows = []
        for item in shortages:
            if isinstance(item, dict):
                shortage_rows.append({
                    "Category": item.get("category") or item.get("resource_name"),
                    "Requested": item.get("requested_quantity"),
                    "Available": item.get("available_quantity"),
                    "Shortage": item.get("shortage_quantity", item.get("shortage")),
                    "Unit": item.get("unit"),
                    "Status": item.get("status"),
                    "Reason": item.get("reason"),
                })
            else:
                shortage_rows.append({"Finding": str(item)})
        st.dataframe(shortage_rows, hide_index=True, width="stretch")
    policy = result.get("policy") or {}
    citations = policy.get("sources") or (result.get("allocation") or {}).get("policy_citations") or []
    if citations:
        st.write("**Policy citations**")
        st.dataframe([{
            "Document": item.get("document_name"), "Version": item.get("document_version"),
            "Locator": item.get("source_locator") or item.get("section_heading") or item.get("page_number"),
            "Citation": item.get("reference"),
        } for item in citations], hide_index=True, width="stretch")
    missing = result.get("missing_information") or []
    if missing:
        st.warning("Unresolved information: " + ", ".join(str(item) for item in missing))
    if allocation:
        fulfillment = allocation.get("fulfillment_status", "NOT_QUANTIFIED")
        readiness = {
            "FULL": "Resources identified for human review",
            "PARTIAL": "Insufficient resources — partial availability",
            "UNAVAILABLE": "Insufficient resources — none eligible and available",
            "NOT_QUANTIFIED": "Quantity or unit needs clarification",
        }.get(fulfillment, "Readiness not established")
        st.write(f"**Allocation readiness:** {readiness}")
        requested_assistance = allocation.get("requested_assistance") or []
        if requested_assistance:
            st.write("**Persisted requested assistance**")
            st.dataframe([{
                "Category": item.get("category"),
                "Requested": item.get("requested_quantity"),
                "Unit": item.get("unit") or "Not recorded",
            } for item in requested_assistance if isinstance(item, dict)], hide_index=True, width="stretch")
        st.write(f"**Proposal result:** {fulfillment} · Partial fulfillment: {'Yes' if allocation.get('partial_fulfillment') else 'No'} · Review status: {allocation.get('review_status', 'Not available')}")
        st.write("**Proposal summary:** " + str(allocation.get("recommendation_summary", "No proposal summary available.")))


with analysis_tab:
    if requests_error:
        st.warning(requests_error)
    elif not requests:
        st.info("There are no relief requests to analyze.")
    else:
        options = {}
        for item in requests:
            reference = item.get("public_reference_id") or f"Request #{item['id']}"
            options[f"{reference} · {item['priority']} · {item['status']}"] = item["id"]
        labels = list(options)
        preselected_id = st.session_state.get("supervisor_selected_request_id")
        default_index = next((index for index, label in enumerate(labels) if options[label] == preselected_id), 0)
        selected = options[st.selectbox("Relief request", labels, index=default_index)]
        selected_request = next((item for item in requests if item.get("id") == selected), {})
        if selected_request.get("location_uncertain"):
            st.warning("This request’s persisted location classification is marked uncertain. The workflow rechecks geographic and administrative eligibility; uncertainty is shown to the human reviewer and does not by itself reject an eligible request.")
        if selected_request.get("status") not in {"SUBMITTED", "PENDING", "PENDING_ANALYSIS", "MANUAL_REVIEW", "UNDER_REVIEW"}:
            st.warning("This request is not currently eligible for a new Supervisor proposal. Review its current lifecycle status first.")
        with st.form("supervisor_analysis"):
            quantities_text = st.text_input("Requested inventory quantities (optional)", help="Use comma-separated inventory_id:quantity pairs, for example 12:5,18:2.")
            policy_document = st.number_input("Policy document ID (optional)", min_value=0, step=1)
            policy_question = st.text_input("Policy question (required only with a document)")
            reviewer_id = st.number_input("Reviewer user ID (optional; 0 allows any authorized reviewer)", min_value=0, step=1)
            review_timeout_hours = st.number_input("Review deadline in hours", min_value=1, max_value=168, value=24)
            vehicle_id = st.number_input("Vehicle ID for review (optional; 0 for none)", min_value=0, step=1)
            submitted = st.form_submit_button("Run read-only analysis", type="primary", disabled=selected_request.get("status") not in {"SUBMITTED", "PENDING", "PENDING_ANALYSIS", "MANUAL_REVIEW", "UNDER_REVIEW"})
            prepare = st.form_submit_button("Analyze and prepare approval", disabled=selected_request.get("status") not in {"SUBMITTED", "PENDING", "PENDING_ANALYSIS", "MANUAL_REVIEW", "UNDER_REVIEW"})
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
                    render_record_details(result, title="Recommendation summary")
                    workflow, workflow_error = request_api("GET", f"/approvals/{result['id']}/workflow")
                    if workflow_error:
                        st.warning(workflow_error)
                    elif isinstance(workflow, dict):
                        st.write(f"Workflow state: {workflow.get('status', 'Unknown')}")
                    run_records, run_error = request_api("GET", f"/agent-runs/workflow/{result.get('workflow_id')}")
                    if run_error:
                        st.warning("Agent execution details are temporarily unavailable.")
                    elif run_records:
                        supervisor_run = next((item for item in run_records if item.get("agent_name") == "SUPERVISOR"), None)
                        if supervisor_run and isinstance(supervisor_run.get("output_data"), dict):
                            render_supervisor_result(supervisor_run["output_data"], title="Persisted workflow findings")
                else:
                    st.session_state["supervisor_result"] = result
                    st.success("Analysis completed. Review it before preparing an approval request.")
                    render_supervisor_result(result)
with result_tab:
    result = st.session_state.get("supervisor_result")
    if not result:
        st.info("Run an analysis to view a verified Supervisor response.")
    else:
        st.warning("This recommendation is not an approval and has not reserved inventory.")
        render_supervisor_result(result, title="Analysis summary")
        allocation = result.get("allocation") if isinstance(result, dict) else None
        if allocation:
            st.caption("Use the Human Approval Center to review a separately persisted approval request. Do not copy or edit AI output into an allocation directly.")
with activity_tab:
    if runs_error: st.warning(runs_error)
    elif not runs: st.info("No agent runs have been recorded.")
    else:
        for run in runs:
            with st.expander(f"{run.get('agent_name', 'Agent')} · {run.get('execution_status', 'Unknown')} · {run.get('started_at', '')}"):
                st.write(f"**Workflow:** {run.get('workflow_id', 'Not recorded')} · **Completed:** {run.get('completed_at') or 'In progress'}")
                output = run.get("output_data")
                if run.get("execution_status") == "FAILED" and isinstance(output, dict):
                    categories = {
                        "NVIDIA_AUTHENTICATION_FAILURE", "NVIDIA_RATE_LIMITED",
                        "NVIDIA_MODEL_OR_REQUEST_FAILURE", "NVIDIA_PROVIDER_UNAVAILABLE",
                        "NVIDIA_PROVIDER_FAILURE", "STRUCTURED_OUTPUT_FAILURE",
                        "LANGGRAPH_CHECKPOINT_FAILURE", "DATABASE_TRANSACTION_FAILURE",
                        "INTERNAL_WORKFLOW_FAILURE",
                    }
                    stages = {
                        "EXECUTION_RECORD_PERSISTENCE", "INTAKE_PROCESSING",
                        "SPECIALIST_ANALYSIS", "APPROVAL_CHECKPOINT_INITIALIZATION",
                        "APPROVAL_RECORD_PERSISTENCE", "FAILURE_FINALIZATION",
                    }
                    category = output.get("failure_category")
                    stage = output.get("failure_stage")
                    correlation = output.get("correlation_reference")
                    st.warning("This execution failed. Safe diagnostic details are shown without provider messages, request data, or exception text.")
                    if category in categories:
                        st.write(f"**Failure category:** {category}")
                    if stage in stages:
                        st.write(f"**Failure stage:** {stage}")
                    if isinstance(correlation, str) and re.fullmatch(r"supervisor-[a-f0-9]{32}", correlation):
                        st.write(f"**Correlation reference:** `{correlation}`")
                elif isinstance(output, dict):
                    if "result" in output and isinstance(output["result"], dict):
                        output = output["result"]
                    render_supervisor_result(output, title="Recorded execution")
                elif run.get("execution_status") == "FAILED":
                    st.warning("This execution failed; detailed error payload is intentionally not displayed.")
