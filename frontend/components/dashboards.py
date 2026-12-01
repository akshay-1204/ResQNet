"""Role-specific Streamlit dashboard views."""

from typing import Any

import streamlit as st

from components.citizen_profile import ensure_citizen_profile
from components.command_center import render_command_center
from services.api_client import get_collection, request_api


def render_citizen_dashboard(user: dict[str, Any]) -> None:
    """Render a citizen's real profile, requests, disasters, and inbox."""
    if not ensure_citizen_profile():
        st.stop()
    profile, profile_error = request_api("GET", "/citizens/me")
    requests_data, requests_error = get_collection("/relief-requests/my-requests")
    disasters, disaster_error = get_collection("/disasters/")
    notifications, notification_error = get_collection("/notifications/me")
    st.title("Citizen Dashboard")
    st.caption(f"Welcome, {user.get('full_name', 'Citizen')}.")
    c1, c2, c3 = st.columns(3)
    c1.metric("My Relief Requests", "—" if requests_data is None else len(requests_data))
    c2.metric("Active Disasters", "—" if disasters is None else sum(d.get("status") == "ACTIVE" for d in disasters))
    c3.metric("Unread Notifications", "—" if notifications is None else sum(not item.get("is_read") for item in notifications))
    profile_tab, requests_tab, disasters_tab, notifications_tab = st.tabs(["My Profile", "Request Tracking", "Available Disasters", "Notifications"])
    with profile_tab:
        if profile_error:
            st.warning(profile_error)
        elif isinstance(profile, dict):
            with st.form("update_citizen_profile"):
                location = st.text_input("Location", value=profile.get("location") or "")
                address = st.text_area("Address", value=profile.get("address") or "")
                emergency_contact = st.text_input("Emergency Contact", value=profile.get("emergency_contact") or "")
                submitted = st.form_submit_button("Save Profile", use_container_width=True)
            if submitted:
                payload = {"location": location.strip(), "address": address.strip() or None, "emergency_contact": emergency_contact.strip() or None}
                _, error = request_api("PUT", "/citizens/me", payload=payload)
                if error: st.error(error)
                else: st.success("Profile saved.")
    with requests_tab:
        if requests_error: st.warning(requests_error)
        elif not requests_data: st.info("You have not submitted a relief request yet.")
        else: st.dataframe(requests_data, hide_index=True, use_container_width=True)
        st.page_link("pages/01_Relief_Requests.py", label="Submit or manage a relief request")
    with disasters_tab:
        if disaster_error: st.warning(disaster_error)
        elif not disasters: st.info("No disaster events are currently available.")
        else: st.dataframe([d for d in disasters if d.get("status") == "ACTIVE"], hide_index=True, use_container_width=True)
    with notifications_tab:
        if notification_error: st.warning(notification_error)
        elif not notifications: st.info("You have no notifications.")
        else:
            for notification in notifications:
                with st.container(border=True):
                    st.markdown(f"**{notification['title']}**")
                    st.write(notification["message"])
                    st.caption(f"{notification.get('created_at', '')} · Email: {notification.get('email_status', 'NOT_REQUIRED')}")
                    if not notification.get("is_read") and st.button("Mark as read", key=f"read_{notification['id']}"):
                        _, error = request_api("PATCH", f"/notifications/{notification['id']}/read")
                        if error: st.error(error)
                        else: st.rerun()


def render_role_dashboard(user: dict[str, Any]) -> None:
    """A useful landing page for configured non-citizen roles."""
    role = str(user.get("role", "")).upper()
    st.title(f"{role.replace('_', ' ').title()} Dashboard")
    st.caption("Use the navigation links available for your authorized role.")
    if role == "VOLUNTEER":
        profile, error = request_api("GET", "/volunteers/me")
        if error and "not found" in error.lower(): st.info("Complete your volunteer profile from Volunteer Management.")
        elif error: st.warning(error)
        elif isinstance(profile, dict): st.json(profile)
    elif role == "ORGANIZATION":
        organization, error = request_api("GET", "/organizations/me")
        if error: st.warning(error)
        elif isinstance(organization, dict):
            st.subheader(organization["name"])
            st.write(f"Verification status: {organization['verification_status']}")
            st.caption("Operational access requires administrator verification.")
    else:
        disasters, error = get_collection("/disasters/")
        if error: st.warning(error)
        elif not disasters: st.info("No disaster events are currently available.")
        else: st.dataframe(disasters, hide_index=True, use_container_width=True)


def render_dashboard(user: dict[str, Any]) -> None:
    role = str((user or {}).get("role", "")).upper()
    if role == "CITIZEN": render_citizen_dashboard(user)
    elif role in {"ADMIN", "RELIEF_COORDINATOR"}: render_command_center(user)
    elif role in {"VOLUNTEER", "ORGANIZATION", "SHELTER_MANAGER"}: render_role_dashboard(user)
    else: st.error("This account role is not configured.")
