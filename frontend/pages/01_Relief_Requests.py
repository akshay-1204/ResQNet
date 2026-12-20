import json
import uuid
from pathlib import Path

import streamlit as st
from components.presentation import render_record_details
from services.api_client import get_collection, request_api
from components.geolocation import browser_location, location_observation
from components.page_access import require_page_user

st.set_page_config(
    page_title="Relief Requests | ResQNet",
    page_icon=":rotating_light:",
    layout="wide",
)

css = Path(__file__).resolve().parents[1] / "styles" / "dashboard.css"

if css.exists():
    st.markdown(
        f"<style>{css.read_text(encoding='utf-8')}</style>",
        unsafe_allow_html=True,
    )

user = require_page_user({"CITIZEN", "RELIEF_COORDINATOR", "ADMIN"}, portal_hint="Citizen")
role = str(user.get("role", "")).upper()

hero_title = (
    "Administrator Relief Request Triage"
    if role == "ADMIN"
    else "Relief Request Triage"
    if role == "RELIEF_COORDINATOR"
    else "Relief Request Center"
)
hero_description = (
    "Review Citizen requests, eligibility and location uncertainty. AI analysis, human approval, allocation and dispatch are separate authorized steps."
    if role in {"ADMIN", "RELIEF_COORDINATOR"}
    else "Submit emergencies, monitor requests, and coordinate relief."
)
st.markdown(f"""
<div style="
background:linear-gradient(110deg,#073b78,#087bb6);
padding:28px;border-radius:18px;
border-left:7px solid #fb923c;
margin-bottom:18px">
<h1 style="color:white;margin:0">{hero_title}</h1>
<p style="color:#e0f2fe">{hero_description}</p></div>
""", unsafe_allow_html=True)

def load_requests(*, disaster_id=None, priority=None, request_status=None):
    endpoint = "/relief-requests/my-requests" if role == "CITIZEN" else "/relief-requests/"
    if role != "CITIZEN":
        filters = []
        if disaster_id is not None:
            filters.append(f"disaster_id={int(disaster_id)}")
        if priority:
            filters.append(f"priority={priority}")
        if request_status:
            filters.append(f"status={request_status}")
        if filters:
            endpoint += "?" + "&".join(filters)

    data, error = request_api("GET", endpoint)
    if error:
        st.warning(f"Cannot load requests: {error}")
        return None
    if not isinstance(data, list):
        st.error("Unexpected request response format.")
        return None
    return data


if role == "CITIZEN":
    from components.citizen_profile import ensure_citizen_profile

    if not ensure_citizen_profile():
        st.stop()

if st.session_state.pop("relief_created", False):
    st.success("Relief request submitted successfully!")

disasters, disasters_error = get_collection("/disasters/")
active_disasters = [
    disaster for disaster in (disasters or [])
    if disaster.get("status") in {"ACTIVE", "RESPONSE"}
]

request_filters = {}
if role in {"ADMIN", "RELIEF_COORDINATOR"}:
    st.subheader("Administrator request triage" if role == "ADMIN" else "Relief request triage")
    filter_columns = st.columns(3)
    with filter_columns[0]:
        disaster_filter_options = {"All disasters": None}
        disaster_filter_options.update({
            f"{item.get('public_reference_id') or item.get('event_name', 'Disaster')} — {item.get('event_name', '')}": item.get("id")
            for item in (disasters or []) if item.get("id") is not None
        })
        selected_disaster_filter = st.selectbox("Filter by disaster", list(disaster_filter_options), key="admin_relief_disaster_filter")
    with filter_columns[1]:
        selected_priority_filter = st.selectbox("Filter by priority", ["All priorities", "CRITICAL", "HIGH", "MEDIUM", "LOW"], key="admin_relief_priority_filter")
    with filter_columns[2]:
        selected_status_filter = st.selectbox("Filter by status", [
            "All statuses", "SUBMITTED", "PENDING", "UNDER_REVIEW", "PENDING_ANALYSIS",
            "MANUAL_REVIEW", "AWAITING_APPROVAL", "APPROVED", "ALLOCATED", "DISPATCHED",
            "IN_PROGRESS", "PARTIALLY_FULFILLED", "DELIVERED", "REJECTED", "CANCELLED",
        ], key="admin_relief_status_filter")
    request_filters = {
        "disaster_id": disaster_filter_options.get(selected_disaster_filter),
        "priority": None if selected_priority_filter == "All priorities" else selected_priority_filter,
        "request_status": None if selected_status_filter == "All statuses" else selected_status_filter,
    }

requests_data = load_requests(**request_filters)

count = len(requests_data) if requests_data is not None else None
pending = None
approved = None

if requests_data is not None:
    pending = sum(
        str(r.get("status", "")).upper() in {
            "SUBMITTED",
            "PENDING",
            "UNDER_REVIEW",
            "PENDING_ANALYSIS",
            "MANUAL_REVIEW",
            "AWAITING_APPROVAL",
        }
        for r in requests_data
    )
    approved = sum(
        str(r.get("status", "")).upper() == "APPROVED"
        for r in requests_data
    )

c1, c2, c3 = st.columns(3)

c1.metric("Total Requests", count if count is not None else "--")
c2.metric("Pending", pending if pending is not None else "--")
c3.metric("Approved", approved if approved is not None else "--")

if role == "CITIZEN":
    submit_tab, history_tab = st.tabs(["Submit Relief Request", "Request Tracking"])
else:
    history_tab, submit_tab = st.tabs([
        "Administrator request triage" if role == "ADMIN" else "Relief request triage",
        "Citizen submission (not available to this role)",
    ])

with submit_tab:
    if role != "CITIZEN":
        st.info(
            "Request submission is available to Citizen accounts."
        )
    else:
        st.subheader("Request Emergency Assistance")
        st.caption(
            "Provide accurate details of the assistance needed."
        )

        st.markdown("#### Incident Location")
        st.caption("Enter the incident address, or optionally share your current device location and confirm it is the incident location. GPS is requested only after you click the button.")
        st.info("Automatic eligibility checks both the confirmed map location and every administrative field configured for the disaster. A missing configured field (such as a PIN code), or a conflict between the address and geographic boundary, routes the request to authorized review. Emergency SOS remains available.")
        gps_mode = st.radio("Location method", ["Address only", "Use current location"], horizontal=True)
        detected_location = None
        if gps_mode == "Use current location":
            detected_location = browser_location()
            if isinstance(detected_location, dict):
                try:
                    observation = location_observation(detected_location)
                    st.caption(f"Browser location captured · accuracy ±{observation['location_accuracy_m']:.0f} m · {observation['location_captured_at']}. This is not continuous tracking.")
                except ValueError:
                    observation = None
                    st.warning("The detected point has not been confirmed as the incident location. You may submit the address only.")
            else:
                observation = None
                st.info("Use the address below if device location is unavailable or denied. GPS is optional.")
        else:
            observation = None

        with st.form("live_relief_request"):
            left, right = st.columns(2)

            with left:
                if disasters_error:
                    st.warning(f"Cannot load disasters: {disasters_error}")
                    disaster_id = None
                elif not active_disasters:
                    st.info("No active disaster event is available for a new request.")
                    disaster_id = None
                else:
                    disaster_options = {
                        f"#{item['id']} — {item['event_name']} ({item['affected_location']})": item["id"]
                        for item in active_disasters
                    }
                    selected_disaster = st.selectbox(
                        "Active Disaster", list(disaster_options), index=None,
                        placeholder="Choose the disaster that applies to this incident",
                    )
                    disaster_id = disaster_options.get(selected_disaster) if selected_disaster else None

                assistance = st.selectbox(
                    "Assistance Type",
                    [
                        "FOOD",
                        "DRINKING_WATER",
                        "MEDICAL_ASSISTANCE",
                        "EMERGENCY_RESCUE",
                        "EVACUATION",
                        "TEMPORARY_SHELTER",
                        "TRANSPORTATION",
                        "CLOTHING",
                        "ESSENTIAL_MEDICINES",
                        "SANITATION_SUPPLIES",
                        "OTHER_ESSENTIAL_ASSISTANCE",
                    ],
                )

                people = st.number_input(
                    "People Affected",
                    min_value=1,
                    value=1,
                    step=1,
                )
                requested_quantity = None
                if assistance == "FOOD":
                    requested_quantity = st.number_input(
                        "Food packets requested",
                        min_value=1,
                        value=5,
                        step=1,
                        help="Availability and the authoritative inventory unit are checked later during human-reviewed matching.",
                    )

            with right:
                location = st.text_input(
                    "Incident address",
                    placeholder="State, district, town, village, ward, locality, landmark",
                )
                state, district = st.columns(2)
                with state:
                    incident_state = st.text_input("Incident state", max_chars=100)
                with district:
                    incident_district = st.text_input("Incident district", max_chars=120)
                city, ward = st.columns(2)
                with city:
                    incident_city = st.text_input("Incident city or town", max_chars=120)
                with ward:
                    incident_ward = st.text_input("Incident ward", max_chars=120)
                mandal, village = st.columns(2)
                with mandal:
                    incident_mandal = st.text_input("Mandal (optional)", max_chars=120)
                with village:
                    incident_village = st.text_input("Village (optional)", max_chars=120)
                area, pin_code = st.columns(2)
                with area:
                    incident_locality = st.text_input("Area or locality (optional)", max_chars=160)
                with pin_code:
                    incident_postal_code = st.text_input(
                        "PIN code",
                        max_chars=12,
                        help="Enter the actual incident PIN code. It is required for automatic eligibility when the selected disaster has a PIN configured for its affected area.",
                    )
                incident_landmark = st.text_input("Nearby landmark (optional)", max_chars=160)

                description = st.text_area(
                    "Describe the Emergency",
                    placeholder="Explain the urgent assistance needed",
                    height=135,
                )

                confirm_incident_location = st.checkbox(
                    "I confirm the address above is the actual incident location",
                    value=bool(observation),
                )

            submitted = st.form_submit_button(
                "Submit Relief Request",
                width="stretch",
                type="primary",
            )

        if submitted:
            error = None
            incident_address = ", ".join(
                part for part in (
                    location.strip(),
                    f"Landmark: {incident_landmark.strip()}" if incident_landmark.strip() else "",
                ) if part
            )

            if disaster_id is None:
                error = "Select an active disaster before submitting a request."
            elif len(incident_address) < 2:
                error = "Location must contain at least 2 characters."
            elif len(incident_address) > 200:
                error = "Location must be at most 200 characters."
            elif len(description.strip()) < 5:
                error = "Description must contain at least 5 characters."

            if gps_mode == "Use current location" and detected_location is not None and observation is None and error is None:
                error = "Confirm the detected point as the incident location, or select Address only."

            if error:
                st.error(error)
            else:
                payload = {
                    "disaster_id": int(disaster_id),
                    "assistance_type": [assistance],
                    "people_count": int(people),
                    "location": incident_address,
                    "description": description.strip(),
                    "location_source": "BROWSER_GPS" if observation else "MANUAL_ADDRESS",
                    "location_confirmed": bool(confirm_incident_location or observation),
                    "state": incident_state.strip() or None,
                    "district": incident_district.strip() or None,
                    "city": incident_city.strip() or None,
                    "ward": incident_ward.strip() or None,
                    "mandal": incident_mandal.strip() or None,
                    "village": incident_village.strip() or None,
                    "locality": incident_locality.strip() or None,
                    "postal_code": incident_postal_code.strip() or None,
                    "resource_requirements": (
                        {"FOOD": int(requested_quantity)}
                        if assistance == "FOOD" and requested_quantity is not None
                        else {}
                    ),
                    "urgent_requirements": (
                        [f"{int(requested_quantity)} food packets"]
                        if assistance == "FOOD" and requested_quantity is not None
                        else []
                    ),
                }

                if observation:
                    payload.update(observation)

                operation_fingerprint = json.dumps(payload, sort_keys=True, ensure_ascii=False)
                if st.session_state.get("relief_operation_fingerprint") != operation_fingerprint:
                    st.session_state["relief_idempotency_key"] = str(uuid.uuid4())
                    st.session_state["relief_operation_fingerprint"] = operation_fingerprint

                _, submit_error = request_api(
                    "POST", "/relief-requests/", payload=payload,
                    extra_headers={"Idempotency-Key": st.session_state["relief_idempotency_key"]},
                    timeout=20,
                )
                if submit_error:
                    st.error(f"Request submission failed: {submit_error}")
                else:
                    st.session_state["relief_created"] = True
                    st.session_state.pop("relief_idempotency_key", None)
                    st.session_state.pop("relief_operation_fingerprint", None)
                    st.rerun()

with history_tab:
    st.subheader(
        "My Relief Requests"
        if role == "CITIZEN"
        else "Relief Request Management"
    )

    if requests_data is None:
        st.warning("Request history is currently unavailable.")
    elif not requests_data:
        st.info("No relief requests found.")
    else:
        display_fields = {
            "Request reference": "public_reference_id",
            "Assistance category": "assistance_type",
            "People affected": "people_count",
            "Priority": "priority",
            "Current status": "status",
            "Submitted": "created_at",
        }
        rows = [
            {label: item.get(key) for label, key in display_fields.items()}
            for item in requests_data
        ]

        st.dataframe(
            rows,
            width="stretch",
            hide_index=True,
        )

        if role == "CITIZEN":
            with st.expander("View Request Details"):
                ids = [r.get("public_reference_id") for r in requests_data if r.get("public_reference_id")]
                selected_id = st.selectbox("Request reference", ids, key="request_detail_id")
                selected = next(r for r in requests_data if r.get("public_reference_id") == selected_id)
                render_record_details(selected, title="Request details")
        else:
            st.subheader("Administrator request review")
            reference_ids = [r.get("public_reference_id") for r in requests_data if r.get("public_reference_id")]
            selected_id = st.selectbox("Request to review", reference_ids, key="admin_request_detail_id")
            selected = next(r for r in requests_data if r.get("public_reference_id") == selected_id)
            categories = selected.get("assistance_type") or []
            if isinstance(categories, str):
                categories = [categories]
            requirements = selected.get("resource_requirements") or {}
            urgency = selected.get("urgent_requirements") or []
            zone = selected.get("location_zone") or "UNKNOWN"
            uncertain = bool(selected.get("location_uncertain"))
            st.write(f"**Request:** {selected.get('public_reference_id')} · **Status:** {selected.get('status', 'Unknown')}")
            st.write(f"**Category:** {', '.join(str(value) for value in categories) or 'Not specified'}")
            st.write(f"**Requested quantities:** {', '.join(f'{key}: {value}' for key, value in requirements.items()) or 'Not quantified'}")
            st.write(f"**Priority / urgency:** {selected.get('priority', 'Unknown')} · {', '.join(str(value) for value in urgency) or 'No separate urgent requirement'}")
            st.write(f"**Location classification:** {zone} · {selected.get('eligibility_outcome', 'eligibility will be revalidated')}")
            accuracy = selected.get("location_accuracy_m")
            st.write(f"**GPS confidence:** {'Uncertain' if uncertain else 'Not marked uncertain'}{f' (reported accuracy ±{accuracy:g} m)' if isinstance(accuracy, (int, float)) else ''}")
            st.write(f"**Incident area:** {', '.join(str(selected.get(key)) for key in ('city', 'district', 'state') if selected.get(key)) or 'Address requires review'}")
            st.write(f"**People affected:** {selected.get('people_count', 'Not recorded')}")
            with st.expander("Citizen's request description"):
                st.write(selected.get("description") or "No description was provided.")
            status = str(selected.get("status", "")).upper()
            next_action = (
                "The request is already in manual review. Proceed to AI analysis, or reject it with a reason."
                if status == "MANUAL_REVIEW"
                else "Choose AI analysis, manual review, or rejection with a reason."
                if status in {"SUBMITTED", "PENDING", "PENDING_ANALYSIS", "UNDER_REVIEW"}
                else "Review the proposal in Human Approvals."
                if status == "AWAITING_APPROVAL"
                else "Review the committed allocation; dispatch is a separate Administrator action."
                if status in {"APPROVED", "ALLOCATED"}
                else "Track the active fulfillment operation."
                if status in {"DISPATCHED", "IN_PROGRESS", "PARTIALLY_FULFILLED", "DELIVERED"}
                else "No further request action is available in this queue."
            )
            st.info(f"**Next available action:** {next_action}")
            if status in {"SUBMITTED", "PENDING", "PENDING_ANALYSIS", "MANUAL_REVIEW", "UNDER_REVIEW"}:
                st.page_link("pages/05_AI_Supervisor.py", label="Open AI Supervisor", icon="🤖")
            elif status == "AWAITING_APPROVAL":
                st.page_link("pages/06_Human_Approvals.py", label="Open Human Approval Center", icon="✅")
            elif status in {"APPROVED", "ALLOCATED", "DISPATCHED", "IN_PROGRESS", "PARTIALLY_FULFILLED", "DELIVERED"}:
                st.page_link("pages/07_Allocation_Tracking.py", label="Open Allocation Tracking", icon="🚚")
            history, history_error = request_api("GET", f"/relief-requests/admin/{selected['id']}/history")
            with st.expander("Request status history"):
                if history_error:
                    st.info("Status history is temporarily unavailable.")
                elif history:
                    st.dataframe([{
                        "From": item.get("prior_status") or "Created",
                        "To": item.get("status"),
                        "Changed": item.get("changed_at"),
                        "Reason": item.get("reason"),
                    } for item in history], hide_index=True, width="stretch")
                else:
                    st.info("No status history is available.")

            eligible_for_analysis = status in {"SUBMITTED", "PENDING", "PENDING_ANALYSIS", "MANUAL_REVIEW", "UNDER_REVIEW"}
            if eligible_for_analysis and st.button("Proceed to AI analysis", type="primary", key=f"analyze_request_{selected['id']}"):
                st.session_state["supervisor_selected_request_id"] = selected["id"]
                st.switch_page("pages/05_AI_Supervisor.py")

            if role in {"ADMIN", "RELIEF_COORDINATOR"} and status in {"SUBMITTED", "PENDING", "PENDING_ANALYSIS", "MANUAL_REVIEW", "UNDER_REVIEW"}:
                triage_actions = ["Reject request"] if status == "MANUAL_REVIEW" else ["Send to manual review", "Reject request"]
                with st.form(f"request_triage_{selected['id']}"):
                    triage_action = st.radio("Request-level action", triage_actions, horizontal=True)
                    triage_reason = st.text_area("Reason (required)", max_chars=500)
                    triage_submitted = st.form_submit_button("Record request action")
                if triage_submitted:
                    target_status = "MANUAL_REVIEW" if triage_action == "Send to manual review" else "REJECTED"
                    if len(triage_reason.strip()) < 5:
                        st.error("Enter a reason of at least five characters.")
                    else:
                        _, triage_error = request_api("PATCH", f"/relief-requests/{selected['id']}/status",
                            payload={"status": target_status, "reason": triage_reason.strip()})
                        if triage_error:
                            st.error(triage_error)
                        else:
                            st.success(f"{selected_id} recorded as {target_status}.")
                            st.rerun()

st.divider()
st.caption(
    "ResQNet | Emergency Relief Requests | "
    "AI recommendations require human oversight"
)
