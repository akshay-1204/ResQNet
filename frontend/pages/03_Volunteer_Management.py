from pathlib import Path
from typing import Any

import streamlit as st

from components.top_navigation import render_top_navigation
from components.verification_flow import pending_volunteer_review_status, review_action_label, volunteer_review_options
from services.api_client import get_collection, request_api
from components.decision_dialog import queue_review_decision, render_review_confirmation
from components.presentation import render_record_table
from components.page_access import require_page_user


AVAILABILITY = ["AVAILABLE", "ON_DUTY", "UNAVAILABLE"]
SKILLS = [
    "First Aid", "Medical Support", "Search and Rescue", "Food Distribution",
    "Shelter Support", "Transportation", "Communication", "Other",
]


def parse_operational_areas(value: str) -> list[str]:
    """Normalize one area per line or comma into a stable, bounded list."""
    parts = [item.strip() for line in value.splitlines() for item in line.split(",")]
    result: list[str] = []
    seen: set[str] = set()
    for item in parts:
        if not item:
            continue
        if len(item) > 120:
            raise ValueError("Each operational area must be 120 characters or fewer.")
        key = item.casefold()
        if key not in seen:
            result.append(item)
            seen.add(key)
    if len(result) > 50:
        raise ValueError("Enter no more than 50 operational areas.")
    return result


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
    search = st.text_input("Search by reference or skill", key="volunteer_search")
    availability = st.selectbox("Availability filter", ["All", *AVAILABILITY])
    visible = []
    for volunteer in volunteers:
        skills = volunteer.get("skills") or []
        if isinstance(skills, str):
            skills = [skills]
        text = f"{volunteer.get('public_reference_id', '')} {' '.join(map(str, skills))}".casefold()
        if search and search.casefold() not in text:
            continue
        if availability != "All" and volunteer.get("availability_status") != availability:
            continue
        visible.append({
            "Reference": volunteer.get("public_reference_id", "Pending reference"),
            "Skills": ", ".join(map(str, skills)),
            "Availability": volunteer.get("availability_status"),
            "Verification": volunteer.get("verification_status"),
        })
    if visible:
        st.dataframe(visible, hide_index=True, width="stretch")
    else:
        st.info("No volunteers match the selected filters.")


st.set_page_config(page_title="Volunteer Management | ResQNet", page_icon="🙋", layout="wide")
style_path = Path(__file__).resolve().parents[1] / "styles" / "dashboard.css"
if style_path.exists():
    st.markdown(f"<style>{style_path.read_text(encoding='utf-8')}</style>", unsafe_allow_html=True)
user = require_page_user({"VOLUNTEER", "ADMIN", "RELIEF_COORDINATOR"}, portal_hint="Volunteer")
role = str(user.get("role", "")).upper()
render_top_navigation()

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
                areas_text = st.text_area("Operational areas", help="Enter one district, town or service area per line. These areas support discovery and require review when updated.")
                register = st.form_submit_button("Create volunteer profile", type="primary")
            if register:
                try:
                    areas = parse_operational_areas(areas_text)
                except ValueError as exc:
                    st.error(str(exc))
                    st.stop()
                payload = {"skills": skills, "training_details": training.strip() or None, "operational_areas": areas}
                _, error = request_api("POST", "/volunteers/", payload=payload)
                if error: st.error(error)
                else: st.success("Volunteer profile created. It will remain pending until reviewed."); st.rerun()
        elif isinstance(profile, dict):
            st.write(f"**Verification:** {profile.get('verification_status', 'PENDING')}")
            if profile.get("verification_remarks"):
                st.info(f"Administrator review: {profile['verification_remarks']}")
            if profile.get("verification_status") == "ON_HOLD":
                st.warning("Your profile is on hold. Follow the review reason above and provide updates when requested. Emergency reporting remains available.")
            st.write(f"**Availability:** {profile.get('availability_status', 'AVAILABLE')}")
            with st.form("volunteer_profile_update"):
                current_skills = profile.get("skills") or []
                if isinstance(current_skills, str): current_skills = [current_skills]
                skills = st.multiselect("Skills", SKILLS, default=[skill for skill in current_skills if skill in SKILLS])
                training = st.text_area("Training and certifications", value=profile.get("training_details") or "", max_chars=4000)
                current_areas = profile.get("operational_areas") or []
                areas_text = st.text_area("Operational areas", value="\n".join(current_areas), help="One district, town or service area per line. Editing reviewed areas returns the profile to administrator review.")
                save_profile = st.form_submit_button("Save profile")
            if save_profile:
                try:
                    areas = parse_operational_areas(areas_text)
                except ValueError as exc:
                    st.error(str(exc))
                    st.stop()
                _, error = request_api("PUT", "/volunteers/me", payload={"skills": skills, "training_details": training.strip() or None, "operational_areas": areas})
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
            status_filter = st.selectbox("Filter volunteer reviews", ["Pending and on hold", "All", "PENDING", "UNDER_REVIEW", "ON_HOLD", "VERIFIED", "REJECTED", "SUSPENDED"])
            search = st.text_input("Search by volunteer reference or skill", key="volunteer_review_search").casefold()
            verification_options = [item for item in volunteers
                                    if (status_filter == "All" or status_filter == "Pending and on hold" and pending_volunteer_review_status(item.get("verification_status")) or item.get("verification_status") == status_filter)
                                    and (not search or search in f"{item.get('public_reference_id', '')} {' '.join(map(str, item.get('skills') or []))}".casefold())]
            if not verification_options:
                st.info("No volunteer profiles match this review filter.")
            else:
                selected = st.selectbox("Volunteer to review", verification_options, format_func=lambda item: f"{item.get('public_reference_id') or 'Reference pending'} · {item.get('verification_status')}")
                st.write(f"**Reference:** {selected.get('public_reference_id') or 'Pending reference'}")
                skills = selected.get("skills") or []
                if isinstance(skills, str): skills = [skills]
                st.write("**Skills:** " + (", ".join(map(str, skills)) or "Not provided"))
                st.write(f"**Training:** {selected.get('training_details') or 'Not provided'}")
                phone_status = str(selected.get("phone_verification_status") or "UNVERIFIED").upper()
                phone_state = {"MANUAL": "MANUAL — administrator witnessed phone control", "PROVIDER": "PROVIDER — genuine provider verification", "MOCK": "MOCK — not genuine; manual attestation remains available", "UNVERIFIED": "UNVERIFIED — missing or unknown provenance"}.get(phone_status, "UNVERIFIED — unknown provenance")
                identity_state = str(selected.get("identity_verification_status", "PENDING")).replace("_", " ").title()
                identity_method = selected.get("identity_verification_method") or "not submitted"
                if selected.get("identity_verification_is_mock"):
                    identity_method = f"{identity_method} (MOCK — not genuine)"
                st.write(f"**Identity review:** {identity_state} · **Method:** {identity_method} · **Phone:** {phone_state}")
                if not selected.get("phone_verified") and selected.get("public_reference_id"):
                    with st.expander("Record witnessed manual phone verification"):
                        st.caption("Use only after personally witnessing device control in person or completing a callback to a separately obtained trusted number. This does not represent SMS OTP verification.")
                        with st.form(f"manual_phone_{selected['public_reference_id']}"):
                            phone_evidence = st.selectbox("Evidence method", ["IN_PERSON_DEVICE_CONTROL", "CALLBACK_TO_REGISTERED_NUMBER"], format_func=lambda value: "Observed device control in person" if value == "IN_PERSON_DEVICE_CONTROL" else "Callback to registered number")
                            phone_attestation = st.checkbox("I completed the selected check with the account holder")
                            phone_submit = st.form_submit_button("Record manual phone verification")
                        if phone_submit:
                            if not phone_attestation:
                                st.error("Confirm the witnessed check before recording it.")
                            else:
                                _, phone_error = request_api("POST", "/identity/admin/manual-phone-verifications", payload={"public_reference_id": selected["public_reference_id"], "target": "RESPONDER_PHONE", "evidence_type": phone_evidence, "evidence_confirmed": True})
                                if phone_error:
                                    st.error(phone_error)
                                else:
                                    st.success("Manual phone-control evidence recorded.")
                                if not phone_error: st.rerun()
                st.caption("MOCK checks do not establish genuine identity verification. Approval remains blocked until the backend prerequisites are complete.")
                transition_options = volunteer_review_options(selected.get("verification_status"))
                if "VERIFIED" in transition_options and (phone_status not in {"MANUAL", "PROVIDER"} or selected.get("identity_verification_status") != "VERIFIED" or not selected.get("identity_verified_genuine")):
                    st.info("Approval is unavailable until genuine manual/provider phone verification and genuine, non-MOCK identity review are complete.")
                    transition_options = tuple(value for value in transition_options if value != "VERIFIED")
                if not transition_options:
                    st.info("No review transition is available for this status.")
                else:
                    with st.form("admin_volunteer_verification_review"):
                        decision = st.selectbox("Volunteer review decision", transition_options, format_func=review_action_label)
                        remarks = st.text_area("Reason (required for hold, rejection, suspension, and approval)", max_chars=500)
                        submit_review = st.form_submit_button("Prepare volunteer decision", type="primary")
                    if submit_review:
                        if decision in {"ON_HOLD", "REJECTED", "SUSPENDED", "VERIFIED"} and len(remarks.strip()) < 5:
                            st.error("Add a review reason of at least five characters.")
                        else:
                            queue_review_decision(f"/volunteers/{selected['id']}/verification",
                                                  {"verification_status": decision, "remarks": remarks.strip() or None},
                                                  subject=selected.get("public_reference_id") or "Volunteer profile", decision=decision)
                    render_review_confirmation()
                history, history_error = request_api("GET", f"/identity/admin/profile-events?profile_type=VOLUNTEER&profile_id={selected['id']}")
                with st.expander("Volunteer decision history"):
                    if history_error: st.info(history_error)
                    elif history: render_record_table(history)
                    else: st.info("No administrator decisions have been recorded yet.")
