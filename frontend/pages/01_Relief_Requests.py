import os
from pathlib import Path

import requests
import streamlit as st
from services.api_client import get_collection

st.set_page_config(
    page_title="Relief Requests | ResQNet",
    page_icon=":rotating_light:",
    layout="wide",
)

API_BASE = os.getenv(
    "RESQNET_API_URL",
    "http://127.0.0.1:8000",
).rstrip("/")

css = Path(__file__).resolve().parents[1] / "styles" / "dashboard.css"

if css.exists():
    st.markdown(
        f"<style>{css.read_text(encoding='utf-8')}</style>",
        unsafe_allow_html=True,
    )

st.markdown("""
<div style="
background:linear-gradient(110deg,#073b78,#087bb6);
padding:28px;border-radius:18px;
border-left:7px solid #fb923c;
margin-bottom:18px">
<h1 style="color:white;margin:0">Relief Request Center</h1>
<p style="color:#e0f2fe">
Submit emergencies, monitor requests, and coordinate relief.
</p></div>
""", unsafe_allow_html=True)

token = st.session_state.get("token")
user = st.session_state.get("user") or {}
role = str(user.get("role", "")).upper()

if not token:
    st.warning("Please sign in from the ResQNet Home page.")
    st.page_link("app.py", label="Go to Sign In")
    st.stop()

if role not in {"CITIZEN", "RELIEF_COORDINATOR", "ADMIN"}:
    st.error("Your account cannot access this page.")
    st.stop()

headers = {"Authorization": f"Bearer {token}"}


def api_error(response):
    try:
        detail = response.json().get("detail")
        if isinstance(detail, str):
            return detail[:300]
    except (ValueError, AttributeError):
        pass
    return f"HTTP {response.status_code}"


def load_requests():
    endpoint = (
        "/relief-requests/my-requests"
        if role == "CITIZEN"
        else "/relief-requests/"
    )

    try:
        response = requests.get(
            API_BASE + endpoint,
            headers=headers,
            timeout=15,
        )

        if not response.ok:
            st.warning(
                f"Cannot load requests: {api_error(response)}"
            )
            return None

        data = response.json()
        if not isinstance(data, list):
            st.error("Unexpected request response format.")
            return None

        return data

    except (requests.RequestException, ValueError):
        st.error("Cannot load requests from FastAPI.")
        return None


if role == "CITIZEN":
    from components.citizen_profile import ensure_citizen_profile

    if not ensure_citizen_profile():
        st.stop()

if st.session_state.pop("relief_created", False):
    st.success("Relief request submitted successfully!")

requests_data = load_requests()
disasters, disasters_error = get_collection("/disasters/")
active_disasters = [
    disaster for disaster in (disasters or [])
    if disaster.get("status") == "ACTIVE"
]

count = len(requests_data) if requests_data is not None else None
pending = None
approved = None

if requests_data is not None:
    pending = sum(
        str(r.get("status", "")).upper() == "PENDING"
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

submit_tab, history_tab = st.tabs([
    "Submit Relief Request",
    "Request Tracking",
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
                    selected_disaster = st.selectbox("Active Disaster", list(disaster_options))
                    disaster_id = disaster_options[selected_disaster]

                assistance = st.selectbox(
                    "Assistance Type",
                    [
                        "FOOD",
                        "WATER",
                        "MEDICAL",
                        "SHELTER",
                        "RESCUE",
                        "OTHER",
                    ],
                )

                people = st.number_input(
                    "People Affected",
                    min_value=1,
                    value=1,
                    step=1,
                )

            with right:
                location = st.text_input(
                    "Emergency Location",
                    placeholder="Village, town, or area",
                )

                description = st.text_area(
                    "Describe the Emergency",
                    placeholder="Explain the urgent assistance needed",
                    height=135,
                )

            st.markdown("#### Optional GPS Coordinates")
            use_gps = st.checkbox("Include GPS coordinates")

            latitude = None
            longitude = None

            if use_gps:
                gps_left, gps_right = st.columns(2)

                with gps_left:
                    latitude_text = st.text_input(
                        "Latitude",
                        placeholder="e.g. 17.385",
                    )

                with gps_right:
                    longitude_text = st.text_input(
                        "Longitude",
                        placeholder="e.g. 78.4867",
                    )

            submitted = st.form_submit_button(
                "Submit Relief Request",
                use_container_width=True,
                type="primary",
            )

        if submitted:
            error = None

            if disaster_id is None:
                error = "Select an active disaster before submitting a request."
            elif len(location.strip()) < 2:
                error = "Location must contain at least 2 characters."
            elif len(location.strip()) > 200:
                error = "Location must be at most 200 characters."
            elif len(description.strip()) < 5:
                error = "Description must contain at least 5 characters."

            if use_gps and error is None:
                try:
                    latitude = float(latitude_text)
                    longitude = float(longitude_text)

                    if not -90 <= latitude <= 90:
                        error = "Latitude must be between -90 and 90."
                    elif not -180 <= longitude <= 180:
                        error = "Longitude must be between -180 and 180."

                except ValueError:
                    error = "Enter valid numeric GPS coordinates."

            if error:
                st.error(error)
            else:
                payload = {
                    "disaster_id": int(disaster_id),
                    "assistance_type": [assistance],
                    "people_count": int(people),
                    "location": location.strip(),
                    "description": description.strip(),
                }

                if use_gps:
                    payload["latitude"] = latitude
                    payload["longitude"] = longitude

                try:
                    response = requests.post(
                        API_BASE + "/relief-requests/",
                        headers=headers,
                        json=payload,
                        timeout=20,
                    )

                    if response.status_code == 201:
                        st.session_state["relief_created"] = True
                        st.rerun()
                    else:
                        st.error(
                            "Request submission failed: "
                            + api_error(response)
                        )

                except requests.RequestException:
                    st.error(
                        "Cannot connect to the ResQNet backend."
                    )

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
        columns = [
            "id",
            "disaster_id",
            "location",
            "assistance_type",
            "people_count",
            "priority",
            "status",
            "created_at",
        ]

        rows = [
            {key: item.get(key) for key in columns}
            for item in requests_data
        ]

        st.dataframe(
            rows,
            use_container_width=True,
            hide_index=True,
        )

        with st.expander("View Request Details"):
            ids = [r["id"] for r in requests_data]
            selected_id = st.selectbox(
                "Request ID",
                ids,
                key="request_detail_id",
            )

            selected = next(
                r for r in requests_data
                if r["id"] == selected_id
            )

            st.json(selected)

st.divider()
st.caption(
    "ResQNet | Emergency Relief Requests | "
    "AI recommendations require human oversight"
)
