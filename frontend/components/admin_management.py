"""Administrator account and organization review backed by authorized APIs."""
from __future__ import annotations

import streamlit as st

from services.api_client import get_collection, request_api
from components.verification_flow import organization_approval_blockers, organization_decision_options, organization_review_options, review_action_label
from components.decision_dialog import queue_review_decision, render_review_confirmation
from components.presentation import render_record_table


def render_admin_management() -> None:
    st.title("Citizens, volunteers and organizations")
    st.caption("Account and NGO decisions are checked by FastAPI and recorded in the existing audit history.")
    users, users_error = get_collection("/users/")
    organizations, organizations_error = get_collection("/organizations/")
    audit, audit_error = get_collection("/audit-logs/")
    people_tab, ngo_tab, audit_tab = st.tabs(["Accounts", "Organizations", "Audit history"])
    flash = st.session_state.pop("_admin_review_flash", None)
    if flash:
        st.success(flash)

    with people_tab:
        if users_error:
            st.warning(users_error)
        elif not users:
            st.info("No accounts are available.")
        else:
            search = st.text_input("Filter accounts by name, email or role", key="admin_accounts_search")
            filtered = [u for u in users if search.casefold() in f"{u.get('full_name', '')} {u.get('email', '')} {u.get('role', '')}".casefold()]
            st.dataframe([{"Reference": u.get("public_reference_id") or ("Citizen profile incomplete" if u.get("role") == "CITIZEN" else "Reference pending"), "Name": u.get("full_name"), "Email": u.get("email"), "Role": u.get("role"), "Active": u.get("is_active"), "Phone verification": u.get("phone_verification_status", "UNVERIFIED")} for u in filtered], hide_index=True, width="stretch")
            selected = st.selectbox("Account to manage", filtered, format_func=lambda u: f"{u.get('public_reference_id') or ('Citizen profile incomplete' if u.get('role') == 'CITIZEN' else 'Reference pending')} · {u.get('full_name')} · {u.get('role')}") if filtered else None
            if selected:
                with st.form("admin_account_role_update"):
                    roles = ["CITIZEN", "VOLUNTEER", "NGO", "RELIEF_COORDINATOR"]
                    current_role = selected.get("role", "CITIZEN")
                    chosen_role = st.selectbox("Account role", roles, index=roles.index(current_role) if current_role in roles else 0)
                    role_reason = st.text_area("Reason for access change", max_chars=1000)
                    save_role = st.form_submit_button("Save role")
                if save_role:
                    if chosen_role == current_role:
                        st.info("The account already has that role.")
                    elif len(role_reason.strip()) < 5:
                        st.error("Enter a reason of at least five characters.")
                    else:
                        queue_review_decision(f"/users/{selected['id']}/role", {"role": chosen_role, "remarks": role_reason.strip()},
                                              subject=selected.get("public_reference_id") or selected.get("full_name", "Account"),
                                              decision=f"Change role to {chosen_role}")
                active = bool(selected.get("is_active"))
                with st.form(f"account_status_form_{selected['id']}"):
                    status_reason = st.text_area("Reason for account status change", max_chars=1000)
                    change_status = st.form_submit_button("Deactivate account" if active else "Reactivate account")
                if change_status:
                    if len(status_reason.strip()) < 5:
                        st.error("Enter a reason of at least five characters.")
                    else:
                        queue_review_decision(f"/users/{selected['id']}/status", {"is_active": not active, "remarks": status_reason.strip()},
                                              subject=selected.get("public_reference_id") or selected.get("full_name", "Account"),
                                              decision="Deactivate account" if active else "Reactivate account")

    with ngo_tab:
        if organizations_error:
            st.warning(organizations_error)
        elif not organizations:
            st.info("No organization applications are available.")
        else:
            status_filter = st.selectbox("Filter organizations by review status", ["All", "PENDING", "UNDER_REVIEW", "ON_HOLD", "VERIFIED", "REJECTED", "SUSPENDED"])
            search = st.text_input("Search organizations by name or public reference", key="admin_organizations_search").casefold()
            visible_organizations = [o for o in organizations if (status_filter == "All" or o.get("verification_status") == status_filter) and (not search or search in f"{o.get('name','')} {o.get('public_reference_id','')}".casefold())]
            st.dataframe([{"Reference": o.get("public_reference_id"), "Name": o.get("name"), "Approval": o.get("verification_status"), "Registration": o.get("registration_verification_status"), "Identity": o.get("identity_verification_status"), "Representative phone": o.get("representative_phone_verification_status", "UNVERIFIED"), "Contact phone": o.get("contact_verification_status", "UNVERIFIED")} for o in visible_organizations], hide_index=True, width="stretch")
            if not visible_organizations:
                st.info("No organizations match the selected review filter.")
            selected_org = st.selectbox("Organization to review", visible_organizations, format_func=lambda o: f"{o.get('public_reference_id') or 'Reference pending'} · {o.get('name')} · {o.get('verification_status')}") if visible_organizations else None
            if selected_org:
                st.caption(f"Registration number: {selected_org.get('registration_number') or 'Not provided'} · Authority: {selected_org.get('registration_authority') or 'Not provided'}")
                def phone_label(state: str | None) -> str:
                    state = str(state or "UNVERIFIED").upper()
                    return {"MANUAL": "MANUAL — Administrator witnessed control", "PROVIDER": "PROVIDER — genuine provider verification", "MOCK": "MOCK — not genuine; manual verification still available", "UNVERIFIED": "UNVERIFIED — evidence missing or provenance unknown"}.get(state, "UNVERIFIED — provenance unknown")
                rep_status = selected_org.get("representative_phone_verification_status", "UNVERIFIED")
                contact_status = selected_org.get("contact_verification_status", "UNVERIFIED")
                identity_status = selected_org.get("identity_verification_status", "PENDING")
                identity_method = selected_org.get("representative_identity_verification_method") or "not submitted"
                identity_mock = selected_org.get("representative_identity_verification_is_mock")
                identity_provenance = "MOCK (not genuine)" if identity_mock else identity_method
                st.caption(f"Representative identity: {identity_status.replace('_', ' ').title()} · method: {identity_provenance} · representative phone: {phone_label(rep_status)} · organization contact phone: {phone_label(contact_status)}")
                st.caption(f"Registration review: {selected_org.get('registration_verification_status', 'PENDING').replace('_', ' ').title()} · organization approval: {selected_org.get('verification_status', 'PENDING').replace('_', ' ').title()}")
                phone_targets = []
                if str(rep_status).upper() not in {"MANUAL", "PROVIDER"}:
                    phone_targets.append("RESPONDER_PHONE")
                if str(contact_status).upper() not in {"MANUAL", "PROVIDER"}:
                    phone_targets.append("ORGANIZATION_CONTACT_PHONE")
                if phone_targets and selected_org.get("public_reference_id"):
                    with st.expander("Record witnessed representative phone verification"):
                        st.caption("This manual attestation is separate from SMS OTP. Choose the exact number for which control was witnessed. Use only after personally witnessing device control in person or completing a callback through a separately obtained trusted channel.")
                        with st.form(f"manual_org_phone_{selected_org['public_reference_id']}"):
                            phone_target = st.selectbox("Phone to verify", phone_targets, format_func=lambda value: "Representative account phone" if value == "RESPONDER_PHONE" else "Organization contact phone")
                            phone_evidence = st.selectbox("Evidence method", ["IN_PERSON_DEVICE_CONTROL", "CALLBACK_TO_REGISTERED_NUMBER"], format_func=lambda value: "Observed device control in person" if value == "IN_PERSON_DEVICE_CONTROL" else "Callback to registered number")
                            phone_attestation = st.checkbox("I completed the selected check with the authorized representative")
                            phone_submit = st.form_submit_button("Record manual representative phone verification")
                        if phone_submit:
                            if not phone_attestation:
                                st.error("Confirm the witnessed check before recording it.")
                            else:
                                _, phone_error = request_api("POST", "/identity/admin/manual-phone-verifications", payload={"public_reference_id": selected_org["public_reference_id"], "target": phone_target, "evidence_type": phone_evidence, "evidence_confirmed": True})
                                if phone_error:
                                    st.error(phone_error)
                                else:
                                    st.success("Manual phone-control evidence recorded.")
                                if not phone_error: st.rerun()
                if selected_org.get("verification_remarks"):
                    st.caption(f"Latest review note: {selected_org['verification_remarks']}")
                approval_blockers = organization_approval_blockers(selected_org)
                if approval_blockers:
                    st.info("Approval is unavailable until: " + "; ".join(approval_blockers) + ".")
                    if selected_org.get("registration_verification_status") != "VERIFIED":
                        st.caption(
                            "Registration review is separate from representative identity review. Verify the supplied "
                            "registration details against qualifying original or official evidence before selecting approval."
                        )
                with st.form("admin_organization_review"):
                    current_registration = selected_org.get("registration_verification_status", "PENDING")
                    status_options = ["NO_CHANGE", *organization_decision_options(selected_org)]
                    registration_options = ["NO_CHANGE", *organization_review_options(current_registration)]
                    status = st.selectbox(
                        "Organization decision", status_options, index=0,
                        format_func=lambda value: "No change" if value == "NO_CHANGE" else review_action_label(value),
                    )
                    registration = st.selectbox(
                        "Registration decision", registration_options, index=0,
                        format_func=lambda value: "No change" if value == "NO_CHANGE" else review_action_label(value),
                    )
                    registration_evidence_type = None
                    registration_evidence_reviewed = False
                    if registration == "VERIFIED":
                        registration_evidence_type = st.selectbox(
                            "Manual registration evidence",
                            ["GOVERNMENT_REGISTRATION_CERTIFICATE_IN_PERSON", "OFFICIAL_REGISTRY_LOOKUP"],
                            format_func=lambda value: "Original official certificate inspected in person" if value.endswith("IN_PERSON") else "Official registry record independently checked",
                        )
                        registration_evidence_reviewed = st.checkbox(
                            "I personally reviewed the stated NGO registration evidence and confirm the supplied registration details match it",
                        )
                    remarks = st.text_area("Review reason", max_chars=1000)
                    submit = st.form_submit_button("Review organization")
                if submit:
                    if status == "NO_CHANGE" and registration == "NO_CHANGE":
                        st.error("Choose at least one allowed status transition before saving.")
                    elif registration == "VERIFIED" and not registration_evidence_reviewed:
                        st.error("Confirm that you personally reviewed qualifying NGO registration evidence before approval.")
                    elif not remarks.strip():
                        st.error("Record a review reason before saving this decision.")
                    else:
                        payload = {"remarks": remarks.strip()}
                        if status != "NO_CHANGE":
                            payload["verification_status"] = status
                        if registration != "NO_CHANGE":
                            payload["registration_verification_status"] = registration
                            if registration == "VERIFIED":
                                payload["manual_registration_evidence_type"] = registration_evidence_type
                                payload["manual_registration_evidence_reviewed"] = registration_evidence_reviewed
                        decision = status if status != "NO_CHANGE" else registration
                        queue_review_decision(f"/organizations/{selected_org['id']}/verification", payload,
                                              subject=selected_org.get("public_reference_id") or selected_org.get("name", "Organization"),
                                              decision=decision)
                history, history_error = request_api("GET", f"/identity/admin/profile-events?profile_type=NGO&profile_id={selected_org['id']}")
                with st.expander("Organization decision history"):
                    if history_error: st.info(history_error)
                    elif history: render_record_table(history)
                    else: st.info("No administrator decisions have been recorded yet.")

    with audit_tab:
        if audit_error:
            st.warning(audit_error)
        elif not audit:
            st.info("No audit records are available.")
        else:
            render_record_table(audit)

    # st.tabs executes every tab body in one run. Render the shared confirmation
    # dialog once after all tab content, even when both account and NGO records
    # are selected, to avoid registering the same dialog twice.
    render_review_confirmation()
