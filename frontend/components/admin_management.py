"""Administrator operations backed by existing ResQNet APIs."""

from datetime import datetime, timezone

import streamlit as st

from services.api_client import get_collection, request_api


def save(method: str, path: str, payload: dict) -> None:
    _, error = request_api(method, path, payload=payload)
    if error:
        st.error(error)
    else:
        st.success("Saved successfully.")
        st.rerun()


def render_admin_management() -> None:
    st.title("ResQNet Administration")
    users, users_error = get_collection("/users/")
    disasters, disasters_error = get_collection("/disasters/")
    organizations, organizations_error = get_collection("/organizations/")
    vehicles, vehicles_error = get_collection("/vehicles/")
    audit, audit_error = get_collection("/audit-logs/")
    columns = st.columns(4)
    columns[0].metric("Users", "—" if users is None else len(users))
    columns[1].metric("Active disasters", "—" if disasters is None else sum(item.get("status") == "ACTIVE" for item in disasters))
    columns[2].metric("Organizations", "—" if organizations is None else len(organizations))
    columns[3].metric("Vehicles", "—" if vehicles is None else len(vehicles))
    user_tab, disaster_tab, organization_tab, vehicle_tab, audit_tab = st.tabs(
        ["Users", "Disasters", "Organizations", "Vehicles", "Audit"]
    )
    with user_tab:
        if users_error:
            st.warning(users_error)
        elif users:
            search = st.text_input("Search users by name or email")
            visible = [item for item in users if search.casefold() in f"{item.get('full_name', '')} {item.get('email', '')}".casefold()]
            st.dataframe(visible, hide_index=True, use_container_width=True)
            selected_id = st.selectbox("User", [item["id"] for item in users], format_func=lambda value: next(f"#{item['id']} · {item['full_name']}" for item in users if item["id"] == value))
            selected = next(item for item in users if item["id"] == selected_id)
            roles = ["CITIZEN", "VOLUNTEER", "ORGANIZATION", "SHELTER_MANAGER", "RELIEF_COORDINATOR", "ADMIN"]
            with st.form("admin_user_role"):
                chosen_role = st.selectbox("Role", roles, index=roles.index(selected["role"]) if selected["role"] in roles else 0)
                change_role = st.form_submit_button("Update role")
            if change_role:
                save("PATCH", f"/users/{selected_id}/role", {"role": chosen_role})
            if st.button("Deactivate account" if selected["is_active"] else "Activate account"):
                save("PATCH", f"/users/{selected_id}/status", {"is_active": not selected["is_active"]})
        else:
            st.info("No users available.")
    with disaster_tab:
        if disasters_error:
            st.warning(disasters_error)
        elif disasters:
            st.dataframe(disasters, hide_index=True, use_container_width=True)
            disaster_id = st.selectbox("Disaster", [item["id"] for item in disasters])
            status = st.selectbox("Disaster status", ["ACTIVE", "CONTAINED", "RESOLVED", "CLOSED"])
            if st.button("Update disaster status"):
                save("PATCH", f"/disasters/{disaster_id}/status", {"status": status})
        with st.expander("Create disaster event"):
            with st.form("admin_create_disaster"):
                name = st.text_input("Event name")
                kind = st.text_input("Disaster type")
                location = st.text_input("Affected location")
                severity = st.selectbox("Severity", ["LOW", "MEDIUM", "HIGH", "CRITICAL"])
                created = st.form_submit_button("Create disaster")
            if created:
                save("POST", "/disasters/", {"event_name": name.strip(), "disaster_type": kind.strip(), "affected_location": location.strip(), "severity": severity, "started_at": datetime.now(timezone.utc).isoformat()})
    with organization_tab:
        if organizations_error:
            st.warning(organizations_error)
        elif organizations:
            st.dataframe(organizations, hide_index=True, use_container_width=True)
            organization_id = st.selectbox("Organization", [item["id"] for item in organizations])
            verification = st.selectbox("Organization verification", ["PENDING", "VERIFIED", "REJECTED"])
            if st.button("Update organization verification"):
                save("PATCH", f"/organizations/{organization_id}/verification", {"verification_status": verification})
        with st.expander("Register organization"):
            with st.form("admin_create_organization"):
                name = st.text_input("Organization name")
                address = st.text_input("Address")
                email = st.text_input("Contact email")
                phone = st.text_input("Contact phone")
                submitted = st.form_submit_button("Register organization")
            if submitted:
                save("POST", "/organizations/", {"name": name.strip(), "address": address.strip(), "contact_email": email.strip(), "contact_phone": phone.strip()})
    with vehicle_tab:
        if vehicles_error:
            st.warning(vehicles_error)
        elif vehicles:
            st.dataframe(vehicles, hide_index=True, use_container_width=True)
            vehicle_id = st.selectbox("Vehicle", [item["id"] for item in vehicles])
            availability = st.selectbox("Vehicle availability", ["AVAILABLE", "UNAVAILABLE", "IN_USE"])
            if st.button("Update vehicle availability"):
                save("PATCH", f"/vehicles/{vehicle_id}/availability", {"availability_status": availability})
        with st.expander("Register vehicle"):
            with st.form("admin_create_vehicle"):
                vehicle_type = st.text_input("Vehicle type")
                registration = st.text_input("Registration number (optional)")
                capacity = st.number_input("Seating capacity", min_value=1, value=1)
                organization_id = st.number_input("Organization ID (0 for none)", min_value=0, step=1)
                submitted = st.form_submit_button("Register vehicle")
            if submitted:
                save("POST", "/vehicles/", {"vehicle_type": vehicle_type.strip(), "registration_number": registration.strip() or None, "seating_capacity": int(capacity), "organization_id": int(organization_id) or None})
    with audit_tab:
        if audit_error:
            st.warning(audit_error)
        elif audit:
            st.dataframe(audit, hide_index=True, use_container_width=True)
        else:
            st.info("No audit records available.")
