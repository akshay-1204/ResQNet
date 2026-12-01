import os

import requests
import streamlit as st

API_BASE = os.getenv(
    "RESQNET_API_URL",
    "http://127.0.0.1:8000",
).rstrip("/")


def ensure_citizen_profile():
    token = st.session_state.get("token")

    if not token:
        st.warning("Please sign in first.")
        return False

    headers = {
        "Authorization": f"Bearer {token}"
    }

    try:
        response = requests.get(
            f"{API_BASE}/citizens/me",
            headers=headers,
            timeout=10,
        )
    except requests.RequestException:
        st.error("Cannot connect to FastAPI.")
        return False

    if response.status_code == 200:
        return True

    if response.status_code in (401, 403):
        st.error(
            "Citizen profile access denied. "
            "Please verify your login."
        )
        return False

    if response.status_code != 404:
        st.error(
            "Profile lookup failed: "
            f"HTTP {response.status_code}"
        )
        return False

    st.info(
        "Your account is registered, but your "
        "Citizen profile is not complete."
    )

    st.subheader("Complete Your Citizen Profile")

    with st.form("complete_citizen_profile"):
        location = st.text_input(
            "Location *",
            placeholder="Your town, village, or locality",
        )

        address = st.text_area(
            "Address (optional)"
        )

        emergency_contact = st.text_input(
            "Emergency Contact (optional)"
        )

        submitted = st.form_submit_button(
            "Save Citizen Profile",
            use_container_width=True,
        )

    if not submitted:
        return False

    location = location.strip()
    address = address.strip()
    emergency_contact = emergency_contact.strip()

    if not 2 <= len(location) <= 200:
        st.error(
            "Location must contain 2 to 200 characters."
        )
        return False

    if len(emergency_contact) > 20:
        st.error(
            "Emergency contact must be at most "
            "20 characters."
        )
        return False

    payload = {
        "location": location,
        "address": address or None,
        "emergency_contact": (
            emergency_contact or None
        ),
    }

    try:
        result = requests.post(
            f"{API_BASE}/citizens/",
            headers=headers,
            json=payload,
            timeout=15,
        )
    except requests.RequestException:
        st.error(
            "Profile could not be saved. "
            "Please check the backend connection."
        )
        return False

    if result.status_code == 201:
        st.success("Citizen profile created successfully!")
        st.rerun()

    if result.status_code == 409:
        st.info(
            "A Citizen profile already exists. "
            "Refreshing your dashboard."
        )
        st.rerun()

    if result.status_code in (401, 403):
        st.error(
            "Profile creation was denied. "
            "Please sign in again if necessary."
        )
        return False

    st.error(
        "Profile creation failed: "
        f"HTTP {result.status_code}"
    )
    return False
