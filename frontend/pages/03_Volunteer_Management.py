from pathlib import Path
from typing import Any

import streamlit as st

from components.top_navigation import render_top_navigation
from services.api_client import get_collection, request_api


AVAILABILITY = ["AVAILABLE", "ON_DUTY", "UNAVAILABLE"]
VERIFICATION = ["PENDING", "VERIFIED", "REJECTED"]
SKILLS = [
    "First Aid", "Medical Support", "Search and Rescue", "Food Distribution",
    "Shelter Support", "Transportation", "Communication", "Other",
]


def load_volunteers(role: str) -> tuple[list[dict[str, Any]] | None, str | None]:
    """Load the directory for staff or the current profile for a volunteer."""
    if role in {"ADMIN", "RELIEF_COORDINATOR"}:
        return get_collection("/volunteers/")
    profile, error = request_api("GET", "/volunteers/me")
    if error:
        return None, error
    return ([profile] if isinstance(profile, dict) else None), None


def render_volunteer_directory(volunteers: list[dict[str, Any]] | None, error: str | None, role: str) -> None:
    st.subheader("Volunteer Directory")
    if error:
        if role == "VOLUNTEER" and "not found" in error.lower():
            st.info("Your volunteer profile is not registered yet. Use the Profile tab to create it.")
        else:
            st.warning(error)
        return
    if not volunteers:
        st.info("No volunteer profiles are available.")
        return
    search = st.text_input("Search by volunteer ID or skill", key="volunteer_search")
    availability = st.selectbox("Availability filter", ["All", *AVAILABILITY])
    visible = []
    for volunteer in volunteers:
        skills = volunteer.get("skills") or []
        if isinstance(skills, str):
            skills = [skills]
        text = f"{volunteer['id']} {volunteer.get('user_id')} {' '.join(map(str, skills))}".casefold()
        if search and search.casefold() not in text:
            continue
        if availability != "All" and volunteer.get("availability_status") != availability:
            continue
        visible.append({
            "Volunteer ID": volunteer["id"],
            "User ID": volunteer["user_id"],
            "Organization ID": volunteer.get("organization_id"),
            "Skills": ", ".join(map(str, skills)),
            "Availability": volunteer.get("availability_status"),
            "Verification": volunteer.get("verification_status"),
        })
    if visible:
        st.dataframe(visible, hide_index=True, use_container_width=True)
    else:
        st.info("No volunteers match the selected filters.")


st.set_page_config(page_title="Volunteer Management | ResQNet", page_icon="🙋", layout="wide")
style_path = Path(__file__).resolve().parents[1] / "styles" / "dashboard.css"
if style_path.exists():
    st.markdown(f"<style>{style_path.read_text(encoding='utf-8')}</style>", unsafe_allow_html=True)
render_top_navigation()

user = st.session_state.get("user") or {}
role = str(user.get("role", "")).upper()
if not st.session_state.get("token") or role not in {"VOLUNTEER", "ADMIN", "RELIEF_COORDINATOR"}:
    st.error("Volunteer profiles are available to volunteers and authorized relief staff.")
    st.stop()

st.title("Volunteer Management")
st.caption("Volunteer profiles, availability, and verification are retrieved from FastAPI.")
volunteers, load_error = load_volunteers(role)
if load_error and role != "VOLUNTEER":
    st.warning(load_error)
if volunteers is None:
    total = available = on_duty = verified = None
else:
    total = len(volunteers)
    available = sum(item.get("availability_status") == "AVAILABLE" for item in volunteers)
    on_duty = sum(item.get("availability_status") == "ON_DUTY" for item in volunteers)
    verified = sum(item.get("verification_status") == "VERIFIED" for item in volunteers)
for column, label, value in zip(st.columns(4), ["Profiles", "Available", "On Duty", "Verified"], [total, available, on_duty, verified]):
    with column:
        column.metric(label, "—" if value is None else value)

if role in {"ADMIN", "RELIEF_COORDINATOR"}:
    directory_tab, verify_tab = st.tabs(["Directory", "Verification"])
else:
    profile_tab, directory_tab = st.tabs(["My Profile", "Directory"])

if role == "VOLUNTEER":
    with profile_tab:
        profile, profile_error = request_api("GET", "/volunteers/me")
        if profile_error and "not found" not in profile_error.lower():
            st.warning(profile_error)
        if profile_error and "not found" in profile_error.lower():
            st.info("Complete your volunteer profile. Your account already has the VOLUNTEER role.")
            with st.form("volunteer_registration"):
                skills = st.multiselect("Skills", SKILLS)
                training = st.text_area("Training and certifications", max_chars=4000)
                organization_id = st.number_input("Organization ID (optional; enter 0 for none)", min_value=0, step=1)
                register = st.form_submit_button("Create volunteer profile", type="primary")
            if register:
                payload = {"skills": skills, "training_details": training.strip() or None, "organization_id": int(organization_id) or None}
                _, error = request_api("POST", "/volunteers/", payload=payload)
                if error: st.error(error)
                else: st.success("Volunteer profile created. It will remain pending until reviewed."); st.rerun()
        elif isinstance(profile, dict):
            st.write(f"**Verification:** {profile.get('verification_status', 'PENDING')}")
            st.write(f"**Availability:** {profile.get('availability_status', 'AVAILABLE')}")
            with st.form("volunteer_profile_update"):
                current_skills = profile.get("skills") or []
                if isinstance(current_skills, str): current_skills = [current_skills]
                skills = st.multiselect("Skills", SKILLS, default=[skill for skill in current_skills if skill in SKILLS])
                training = st.text_area("Training and certifications", value=profile.get("training_details") or "", max_chars=4000)
                save_profile = st.form_submit_button("Save profile")
            if save_profile:
                _, error = request_api("PUT", "/volunteers/me", payload={"skills": skills, "training_details": training.strip() or None})
                if error: st.error(error)
                else: st.success("Profile updated."); st.rerun()
            with st.form("volunteer_availability_update"):
                availability = st.selectbox("Availability status", AVAILABILITY, index=AVAILABILITY.index(profile.get("availability_status", "AVAILABLE")))
                save_availability = st.form_submit_button("Update availability")
            if save_availability:
                _, error = request_api("PATCH", "/volunteers/me/availability", payload={"availability_status": availability})
                if error: st.error(error)
                else: st.success("Availability updated."); st.rerun()

with directory_tab:
    render_volunteer_directory(volunteers, load_error, role)

if role in {"ADMIN", "RELIEF_COORDINATOR"}:
    with verify_tab:
        if role != "ADMIN":
            st.info("Volunteer verification is restricted to administrators by the backend.")
        elif not volunteers:
            st.info("No volunteer profiles are available for review.")
        else:
            verification_options = [item for item in volunteers if item.get("verification_status") == "PENDING"]
            if not verification_options:
                st.success("There are no pending volunteer verifications.")
            else:
                selected = st.selectbox("Pending volunteer", verification_options, format_func=lambda item: f"Volunteer #{item['id']} · User #{item['user_id']}")
                st.write({"Skills": selected.get("skills"), "Training": selected.get("training_details"), "Organization": selected.get("organization_id")})
                decision = st.selectbox("Verification decision", ["VERIFIED", "REJECTED"])
                if st.button("Save verification decision", type="primary"):
                    _, error = request_api("PATCH", f"/volunteers/{selected['id']}/verification", payload={"verification_status": decision})
                    if error: st.error(error)
                    else: st.success(f"Volunteer marked {decision.lower()}."); st.rerun()
