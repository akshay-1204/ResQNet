import streamlit as st
from services.api_client import request_api


def ensure_citizen_profile():
    token = st.session_state.get("token")

    if not token:
        st.warning("Please sign in first.")
        return False

    profile, error = request_api("GET", "/citizens/me")
    if not error:
        return True
    if "not found" not in error.lower() and "404" not in error:
        st.error(error)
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
            width="stretch",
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

    _, error = request_api("POST", "/citizens/", payload=payload)
    if not error:
        st.success("Citizen profile created successfully!")
        st.rerun()
    if "conflict" in error.lower():
        st.info(
            "A Citizen profile already exists. "
            "Refreshing your dashboard."
        )
        st.rerun()
    st.error(error)
    return False
