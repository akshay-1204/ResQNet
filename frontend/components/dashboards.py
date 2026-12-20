"""Role-specific Streamlit dashboard views."""

from typing import Any

import streamlit as st

from components.citizen_profile import ensure_citizen_profile
from components.command_center import render_command_center
from components.presentation import render_record_table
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
                submitted = st.form_submit_button("Save Profile", width="stretch")
            if submitted:
                payload = {"location": location.strip(), "address": address.strip() or None, "emergency_contact": emergency_contact.strip() or None}
                _, error = request_api("PUT", "/citizens/me", payload=payload)
                if error: st.error(error)
                else: st.success("Profile saved.")
    with requests_tab:
        if requests_error: st.warning(requests_error)
        elif not requests_data: st.info("You have not submitted a relief request yet.")
        else: render_record_table(requests_data)
        st.page_link("pages/01_Relief_Requests.py", label="Submit or manage a relief request")
    with disasters_tab:
        if disaster_error: st.warning(disaster_error)
        elif not disasters: st.info("No disaster events are currently available.")
        else: render_record_table([d for d in disasters if d.get("status") == "ACTIVE"])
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
        elif isinstance(profile, dict):
            st.subheader("Volunteer profile")
            st.write(f"**Reference:** {profile.get('public_reference_id') or 'Pending profile reference'}")
            st.write(f"**Review status:** {profile.get('verification_status', 'PENDING').replace('_', ' ').title()}")
            if profile.get("verification_remarks"):
                st.info(profile["verification_remarks"])
            st.write(f"**Availability:** {profile.get('availability_status', 'UNAVAILABLE').replace('_', ' ').title()}")
            st.write("**Skills:** " + (", ".join(map(str, profile.get("skills") or [])) or "Not added yet"))
            st.caption("Assignments and support offers are available only after the required genuine verification and administrator approval.")
    elif role in {"ORGANIZATION", "NGO"}:
        organization, error = request_api("GET", "/organizations/me")
        if error: st.warning(error)
        elif isinstance(organization, dict):
            st.subheader(organization["name"])
            status = str(organization.get("verification_status", "PENDING")).upper()
            st.write(f"Verification status: {status}")
            st.write(f"**Reference:** {organization.get('public_reference_id') or 'Pending organization reference'}")
            st.write(f"**Registration review:** {organization.get('registration_verification_status', 'PENDING').replace('_', ' ').title()}")
            st.write(f"**Identity review:** {organization.get('identity_verification_status', 'PENDING').replace('_', ' ').title()}")
            if organization.get("verification_remarks"):
                st.info(organization["verification_remarks"])
            if status == "VERIFIED":
                st.caption("Your organization has been verified by an administrator.")
                overview, overview_error = request_api("GET", "/organizations/me/overview")
                if overview_error:
                    st.warning(overview_error)
                elif isinstance(overview, dict):
                    left, right = st.columns(2)
                    left.metric("Volunteers", overview["volunteer_count"])
                    right.metric("Verified volunteers", overview["verified_volunteer_count"])
                    st.subheader("Organization inventory")
                    if overview["inventory"]: render_record_table(overview["inventory"])
                    else: st.info("No inventory records are available for your organization.")
                    st.subheader("Organization vehicles")
                    if overview["vehicles"]: render_record_table(overview["vehicles"])
                    else: st.info("No vehicles are registered for your organization.")
            elif status == "REJECTED":
                st.caption("Your organization application was rejected. Contact an administrator.")
            else:
                st.caption("Operational access requires administrator verification.")
    else:
        disasters, error = get_collection("/disasters/")
        if error: st.warning(error)
        elif not disasters: st.info("No disaster events are currently available.")
        else: st.dataframe([{"Reference": item.get("public_reference_id"), "Disaster": item.get("event_name"), "Type": item.get("disaster_type"), "Severity": item.get("severity"), "Status": item.get("status")} for item in disasters], hide_index=True, width="stretch")


def render_dashboard(user: dict[str, Any]) -> None:
    role = str((user or {}).get("role", "")).upper()
    if role == "CITIZEN": render_citizen_dashboard(user)
    elif role in {"ADMIN", "RELIEF_COORDINATOR"}: render_command_center(user)
    elif role in {"VOLUNTEER", "ORGANIZATION", "NGO", "SHELTER_MANAGER"}: render_role_dashboard(user)
    else: st.error("This account role is not configured.")
