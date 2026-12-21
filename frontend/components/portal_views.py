"""Role-specific portal screens assembled from authorized FastAPI operations."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
import json
from uuid import uuid4

import folium
import streamlit as st
from streamlit_folium import st_folium

from components.chatbot_ui import render_chatbot
from components.command_center import render_command_center
from components.presentation import render_record_table
from components.decision_dialog import queue_review_decision, render_review_confirmation
from components.dashboards import render_dashboard
from components.geolocation import browser_location, location_observation
from components.verification_flow import identity_review_options, review_action_label
from services.api_client import SAFE_ORGANIZATION_ELIGIBILITY, get_collection, request_api


def _show_records(title: str, path: str, *, empty: str) -> list[dict] | None:
    st.title(title)
    rows, error = get_collection(path)
    if error:
        st.warning(error)
        return None
    if not rows:
        st.info(empty)
        return []
    render_record_table(rows)
    return rows


def _stable_action_key(slot: str, payload: dict) -> str:
    """Keep a client idempotency key stable across retries of the same action."""
    fingerprint = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    fingerprint_key = f"action_fingerprint_{slot}"
    idempotency_key = f"action_key_{slot}"
    if st.session_state.get(fingerprint_key) != fingerprint:
        st.session_state[fingerprint_key] = fingerprint
        st.session_state[idempotency_key] = str(uuid4())
    return st.session_state[idempotency_key]


def _clear_action_key(slot: str) -> None:
    st.session_state.pop(f"action_fingerprint_{slot}", None)
    st.session_state.pop(f"action_key_{slot}", None)


def _disasters(role: str) -> None:
    st.title("Active disasters")
    st.caption("Disaster information comes from the ResQNet API. Exposure zones describe relative geographic exposure and do not guarantee safety.")
    if role == "CITIZEN":
        st.subheader("Find disasters for a confirmed incident location")
        gps = st.radio("Location method", ["Enter an address", "Use my current location"], horizontal=True, key="discover_method")
        observation = None
        if gps == "Use my current location":
            loc = browser_location()
            if isinstance(loc, dict):
                try:
                    observation = location_observation(loc)
                    st.caption(f"Accuracy ±{observation['location_accuracy_m']:.0f} m · captured {observation['location_captured_at']}")
                except ValueError as exc:
                    st.warning(str(exc))
        with st.form("disaster_discovery"):
            address = st.text_input("Incident address or locality", help="A confirmed manual address is accepted when GPS is unavailable.")
            state = st.text_input("State")
            district = st.text_input("District")
            city = st.text_input("City or town")
            area = st.text_input("Area, village, ward or locality")
            postal_code = st.text_input("PIN code", max_chars=12)
            landmark = st.text_input("Nearby landmark (optional)", max_chars=160)
            category = st.selectbox("Assistance category", ["", "FOOD", "DRINKING_WATER", "MEDICAL_ASSISTANCE", "EMERGENCY_RESCUE", "EVACUATION", "TEMPORARY_SHELTER", "TRANSPORTATION", "CLOTHING", "ESSENTIAL_MEDICINES", "SANITATION_SUPPLIES", "OTHER_ESSENTIAL_ASSISTANCE"])
            confirmed = st.checkbox("I confirm this is the actual incident location", value=bool(observation))
            submitted = st.form_submit_button("Find applicable disasters", type="primary")
        if submitted:
            manual_location = ", ".join(part.strip() for part in (address, f"Landmark: {landmark}" if landmark.strip() else "") if part.strip())
            manual_fields = {"state": state or None, "district": district or None, "city": city or None,
                             "locality": area or None, "postal_code": postal_code or None,
                             "category": category or None, "confirmed": confirmed}
            if observation and confirmed:
                # Discovery has a distinct API contract (`accuracy_m` and
                # `captured_at`). Do not forward relief-request field names,
                # which the strict Pydantic schema correctly rejects.
                payload = {
                    "latitude": observation["latitude"],
                    "longitude": observation["longitude"],
                    "accuracy_m": observation["location_accuracy_m"],
                    "captured_at": observation["location_captured_at"],
                    "source": "BROWSER_GPS", "confirmed": True,
                    **manual_fields,
                }
            else:
                payload = {"source": "MANUAL_ADDRESS", "location": manual_location or None, **manual_fields}
            results, error = request_api("POST", "/disasters/discover", payload=payload)
            if error:
                st.warning(error)
            elif not results:
                st.info("No disaster currently matches this confirmed location. You can still use Emergency SOS.")
            else:
                st.session_state["disaster_discovery_results"] = results
        rows = st.session_state.get("disaster_discovery_results", [])
        if rows:
            for item in rows:
                cls = item.get("classification") or {}
                with st.container(border=True):
                    st.subheader(f"{item.get('event_name', 'Disaster')} · {item.get('public_reference_id', '')}")
                    st.write(f"{item.get('disaster_type', 'Type unavailable')} · Severity {item.get('severity', '—')} · Status {item.get('status', '—')}")
                    st.write(item.get("emergency_instructions") or "Follow instructions from local emergency authorities.")
                    if cls:
                        st.metric("Exposure classification", cls.get("zone", "UNKNOWN"), help="Relative exposure only; not a safety guarantee.")
                        st.caption(f"Distance: {cls.get('distance_km') if cls.get('distance_km') is not None else 'Unavailable'} km · {cls.get('confidence', 'Uncertain')} · Zone configuration v{cls.get('config_version', '—')}")
                    st.caption(f"Applicability: {item.get('eligibility', 'MANUAL_REVIEW_REQUIRED')} · {item.get('eligibility_reason') or ''}")
                    if item.get("supported_relief_categories"):
                        st.write("Supported categories: " + ", ".join(item["supported_relief_categories"]))
    else:
        rows, error = get_collection("/disasters/")
        if error:
            st.warning(error)
        elif not rows:
            st.info("No active disasters are available to this account.")
        else:
            active = [x for x in rows if x.get("status") in {"ACTIVE", "RESPONSE", "RECOVERY"}]
            if not active:
                st.info("No relevant active disaster operations are available.")
            for item in active:
                with st.container(border=True):
                    st.subheader(f"{item.get('event_name')} · {item.get('public_reference_id')}")
                    st.write(f"{item.get('disaster_type')} · {item.get('severity')} · {item.get('status')}")
                    st.write(item.get("emergency_instructions") or "No emergency instructions published.")
                    st.caption("Operational eligibility is enforced by the backend; visibility alone does not authorize assignments or offers.")


def _emergency_sos() -> None:
    st.title("Emergency SOS")
    st.error("If there is immediate danger, call India’s emergency number 112 when available.")
    st.caption("You can submit an emergency report without GPS, a verified identity, or an active disaster. Submission does not guarantee emergency service dispatch.")
    gps = st.radio("Location method", ["Address only", "Use current location"], horizontal=True, key="sos_location_method")
    observation = None
    if gps == "Use current location":
        raw = browser_location()
        if isinstance(raw, dict):
            try:
                observation = location_observation(raw)
                st.caption(f"Detected accuracy ±{observation['location_accuracy_m']:.0f} m. Location is not tracked continuously.")
            except ValueError as exc:
                st.warning(str(exc))
    with st.form("emergency_report_form"):
        kind = st.selectbox("Emergency type", ["IMMEDIATE_DANGER", "MEDICAL", "TRAPPED", "EVACUATION", "OTHER"])
        location = st.text_input("Incident address or locality")
        state = st.text_input("State (optional)")
        district = st.text_input("District (optional)")
        city = st.text_input("City or town (optional)")
        area = st.text_input("Mandal, village, ward or area (optional)")
        postal_code = st.text_input("PIN code (optional)", max_chars=12)
        landmark = st.text_input("Nearby landmark (optional)", max_chars=160)
        description = st.text_area("What help is needed?", max_chars=4000)
        confirm = st.checkbox("I confirm this is the actual incident location", value=bool(observation))
        submit = st.form_submit_button("Send emergency report", type="primary", width="stretch")
    if submit:
        report_location = ", ".join(part.strip() for part in (location, f"Landmark: {landmark}" if landmark.strip() else "") if part.strip())
        if len(report_location) < 2 or len(report_location) > 300 or len(description.strip()) < 5:
            st.error("Enter an incident location and a short description.")
            return
        payload = {"report_type": kind, "description": description.strip(), "location": report_location,
                   "state": state.strip() or None, "district": district.strip() or None,
                   "city": city.strip() or None, "locality": area.strip() or None,
                   "postal_code": postal_code.strip() or None}
        if observation and confirm:
            payload.update({"latitude": observation["latitude"], "longitude": observation["longitude"], "accuracy_m": observation["location_accuracy_m"], "source": "BROWSER_GPS", "confirmed": True, "captured_at": observation["location_captured_at"]})
        result, error = request_api("POST", "/emergency-reports/", payload=payload)
        if error:
            st.error(error)
        else:
            st.success(f"Report received · {result.get('public_reference_id', 'Reference unavailable')} · Status {result.get('status', 'UNDER_REVIEW')}")


def _citizen_requests() -> None:
    st.title("My relief requests")
    # The request collection endpoint requires a Citizen profile and responds
    # with 404 when registration has not completed that profile. Resolve this
    # prerequisite first so an expected profile state is not shown as a record
    # lookup failure (while keeping private per-request 404s generic).
    _, profile_error = request_api("GET", "/citizens/me")
    if profile_error == "The requested record was not found or is not available to this account.":
        st.info("Complete your Citizen profile to access request tracking. Emergency SOS remains available.")
        return
    if profile_error:
        st.warning(profile_error)
        return
    rows, error = get_collection("/relief-requests/my-requests")
    if error:
        st.warning(error)
        return
    if not rows:
        st.info("You have not submitted a relief request yet.")
        return
    st.dataframe([{"Reference": x.get("public_reference_id"), "Status": x.get("status"), "Priority": x.get("priority"), "Zone": x.get("location_zone"), "Submitted": x.get("created_at")} for x in rows], hide_index=True, width="stretch")
    refs = [x.get("public_reference_id") for x in rows if x.get("public_reference_id")]
    ref = st.selectbox("Track a request", refs)
    if ref:
        details, detail_error = request_api("GET", f"/relief-requests/reference/{ref}")
        if detail_error:
            st.warning(detail_error)
        else:
            st.write(f"**{details.get('status')}** · {details.get('priority')} priority · Zone {details.get('location_zone', 'UNKNOWN')}")
            if details.get("status") in {"SUBMITTED", "PENDING"} and details.get("id") is not None:
                # The custom GPS component reruns Streamlit when it invalidates
                # an earlier confirmation. Keep the correction controls
                # visible across that rerun instead of collapsing the panel.
                with st.expander("Correct or refresh incident location", expanded=True):
                    st.caption(
                        "A new browser reading is requested only when you choose it. Confirm it is the actual incident location. "
                        "ResQNet rechecks the disaster boundary and affected administrative area before saving. "
                        "If the result remains uncertain, an authorized Administrator must review it."
                    )
                    request_id = details["id"]
                    widget_version_key = f"relief_location_widget_version_{request_id}"
                    st.session_state.setdefault(widget_version_key, 0)
                    input_prefix = f"relief_location_correction_{request_id}_{st.session_state[widget_version_key]}"
                    component_key = f"{input_prefix}_gps"
                    confirmed_key = f"{input_prefix}_confirmed_payload"
                    component_value = browser_location(key=component_key)
                    if isinstance(component_value, dict):
                        if component_value.get("source") == "BROWSER_GPS" and component_value.get("incident_confirmed") is True:
                            st.session_state[confirmed_key] = component_value
                        elif component_value.get("status") in {"ACQUIRING", "UNAVAILABLE", "CLEARED"}:
                            # Component events can be replayed around Streamlit
                            # reruns. An older event must not erase a confirmed
                            # payload for the same capture, while a new capture
                            # or explicit clear invalidates prior consent.
                            confirmed = st.session_state.get(confirmed_key)
                            event_capture = component_value.get("capture_id")
                            confirmed_capture = confirmed.get("capture_id") if isinstance(confirmed, dict) else None
                            event_status = component_value.get("status")
                            if event_status == "ACQUIRING":
                                if event_capture != confirmed_capture:
                                    st.session_state.pop(confirmed_key, None)
                            elif event_capture is None or event_capture == confirmed_capture:
                                st.session_state.pop(confirmed_key, None)
                        else:
                            # Unknown or unconfirmed component data is never
                            # accepted as proof of incident-location consent.
                            st.session_state.pop(confirmed_key, None)
                    correction_location = st.session_state.get(confirmed_key)
                    try:
                        correction_observation = location_observation(correction_location) if correction_location else None
                    except ValueError:
                        correction_observation = None
                    if correction_observation:
                        st.success("The confirmed location is available to this correction form. It will be rechecked by the server when you save.")
                    elif isinstance(component_value, dict) and component_value.get("status") == "ACQUIRING":
                        st.info("The previous confirmation has been cleared. Confirm the fresh reading in the location widget before saving.")
                    elif correction_location:
                        st.info("This reading is not confirmed as the incident location. Confirm it in the location widget before saving.")

                    def correction_text(field: str, label: str, limit: int) -> str:
                        key = f"{input_prefix}_{field}"
                        if key not in st.session_state:
                            st.session_state[key] = details.get(field) or ""
                        return st.text_input(label, max_chars=limit, key=key)

                    with st.form(f"relief_location_correction_form_{details['id']}"):
                        corrected_location = correction_text("location", "Incident address", 200)
                        address_left, address_right = st.columns(2)
                        with address_left:
                            corrected_state = correction_text("state", "State", 100)
                            corrected_city = correction_text("city", "City or town", 120)
                            corrected_mandal = correction_text("mandal", "Mandal", 120)
                            corrected_locality = correction_text("locality", "Area or locality", 160)
                        with address_right:
                            corrected_district = correction_text("district", "District", 120)
                            corrected_ward = correction_text("ward", "Ward", 120)
                            corrected_village = correction_text("village", "Village", 120)
                            corrected_postal_code = correction_text("postal_code", "PIN code", 12)
                        save_location = st.form_submit_button("Recheck and save location")
                    if save_location:
                        if correction_observation is None:
                            st.error("Get and confirm a fresh browser location reading before saving this correction.")
                        elif len(corrected_location.strip()) < 2:
                            st.error("Enter the incident address.")
                        else:
                            correction_payload = {
                                **correction_observation,
                                "location": corrected_location.strip(),
                                "state": corrected_state.strip() or None,
                                "district": corrected_district.strip() or None,
                                "city": corrected_city.strip() or None,
                                "mandal": corrected_mandal.strip() or None,
                                "ward": corrected_ward.strip() or None,
                                "village": corrected_village.strip() or None,
                                "locality": corrected_locality.strip() or None,
                                "postal_code": corrected_postal_code.strip() or None,
                            }
                            _, correction_error = request_api("PUT", f"/relief-requests/{details['id']}", payload=correction_payload)
                            if correction_error:
                                st.error(correction_error)
                            else:
                                st.session_state.pop(confirmed_key, None)
                                st.session_state[widget_version_key] += 1
                                st.success("Incident location saved and rechecked. Request history retains the original submission classification.")
                                st.rerun()
            history, h_error = request_api("GET", f"/relief-requests/reference/{ref}/history")
            if not h_error:
                st.subheader("Status history")
                render_record_table(history if isinstance(history, list) else history.get("history", []))
            progress, p_error = request_api("GET", f"/relief-requests/reference/{ref}/fulfillment")
            if not p_error:
                st.subheader("Delivery progress")
                if not progress:
                    st.info("No approved delivery is available yet.")
                for allocation in progress:
                    st.markdown(f"**{allocation.get('allocation_reference_id')}** · {allocation.get('status')} · Assignment {allocation.get('assignment_reference_id') or 'not assigned'}")
                    for item in allocation.get("items", []):
                        st.caption(f"Allocation item {item['id']} · dispatched {item.get('dispatched_quantity', 0)} · confirmed delivered {item.get('delivered_quantity', 0)}")
                    if allocation.get("assignment_id") and any(item.get("remaining_delivery", 0) > 0 for item in allocation.get("items", [])):
                        with st.expander(f"Confirm delivery for {allocation.get('allocation_reference_id')}"):
                            if st.button("Request delivery verification code", key=f"delivery_otp_{allocation['assignment_id']}"):
                                result, otp_error = request_api("POST", f"/allocations/assignments/{allocation['assignment_id']}/delivery-otp")
                                if otp_error: st.error(otp_error)
                                else: st.info(f"Verification request accepted ({result.get('delivery_mode', 'provider mode')}). Enter the code sent to your verified phone.")
                            items = [item for item in allocation.get("items", []) if item.get("remaining_delivery", 0) > 0]
                            if items:
                                with st.form(f"delivery_confirm_{allocation['assignment_id']}"):
                                    selected_item = st.selectbox("Item received", items, format_func=lambda x: f"Item #{x['id']} · remaining {x['remaining_delivery']}")
                                    delivered = st.number_input("Quantity received", min_value=1, max_value=int(selected_item["remaining_delivery"]), value=1)
                                    otp_code = st.text_input("Six-digit code", max_chars=6, type="password")
                                    confirm_delivery = st.form_submit_button("Confirm received quantity")
                                if confirm_delivery:
                                    if len(otp_code) != 6 or not otp_code.isdigit():
                                        st.error("Enter the six-digit delivery code.")
                                    else:
                                        delivery_payload = {"code": otp_code, "allocation_item_id": selected_item["id"], "quantity_delivered": int(delivered)}
                                        slot = f"delivery_{allocation['assignment_id']}"
                                        delivery_payload["idempotency_key"] = _stable_action_key(slot, delivery_payload)
                                        result, confirm_error = request_api("POST", f"/allocations/assignments/{allocation['assignment_id']}/delivery-confirmation", payload=delivery_payload)
                                        if confirm_error:
                                            st.error(confirm_error)
                                        else:
                                            _clear_action_key(slot)
                                            st.success("Delivery confirmation recorded.")
            if details.get("status") in {"SUBMITTED", "PENDING", "PENDING_ANALYSIS", "MANUAL_REVIEW"}:
                if st.button("Cancel this request", key=f"cancel_{ref}"):
                    result, cancel_error = request_api("POST", f"/relief-requests/reference/{ref}/cancel")
                    if cancel_error:
                        st.error(cancel_error)
                    else:
                        st.success("Request cancellation recorded.")


def _notifications() -> None:
    role = str((st.session_state.get("user") or {}).get("role", "")).upper()
    path = "/notifications/me" if role not in {"ADMIN", "RELIEF_COORDINATOR"} else "/notifications/"
    rows = _show_records("Notifications", path, empty="No notifications are available.")
    if not rows:
        return
    for row in rows:
        if not row.get("is_read") and st.button("Mark as read", key=f"notification_{row.get('id')}"):
            _, error = request_api("PATCH", f"/notifications/{row['id']}/read")
            if error:
                st.error(error)
            else:
                st.rerun()


def _identity(role: str) -> None:
    st.title("Digital identity and verification")
    st.caption("ResQNet identity cards are platform credentials, not government-issued identification.")
    user = st.session_state.get("user") or {}
    st.metric("ResQNet reference", user.get("public_reference_id") or "Not available")
    rows, error = get_collection("/identity/verifications/me")
    if error:
        st.warning(error)
    elif not rows:
        st.info("No identity verification submissions are available.")
    else:
        st.dataframe([{"Status": row.get("status"), "Method": row.get("method"), "Submitted": row.get("submitted_at"), "Purpose": row.get("purpose")} for row in rows], hide_index=True, width="stretch")
        latest = rows[0]
        state = str(latest.get("status", "PENDING")).upper()
        if latest.get("administrator_remarks"):
            st.info(f"Administrator review: {latest['administrator_remarks']}")
        if state == "ON_HOLD":
            st.warning("Your submission is on hold. Follow the administrator’s review note. Emergency reports remain available while review is pending.")
        elif state in {"PENDING", "UNDER_REVIEW"}:
            st.caption("Your submission is awaiting administrator review. Emergency reporting remains available.")
        elif state == "REJECTED":
            st.caption("This submission was not approved. Check the review note for next steps. Emergency reporting remains available.")
    if role != "ADMIN":
        with st.expander("Submit identity verification request"):
            st.caption("Do not enter or upload an Aadhaar number or identity-document image here. A MANUAL request requires an Administrator to inspect the original document in person; ResQNet records only review status and evidence type.")
            with st.form("identity_verification_submit"):
                identity_type = st.selectbox("Identity document type", ["AADHAAR", "VOTER_ID", "DRIVING_LICENCE", "ALTERNATIVE"])
                method = st.selectbox("Verification route", ["MANUAL", "PROVIDER_HOSTED"])
                purpose = st.text_input("Purpose", value="ResQNet responder eligibility review")
                consent = st.checkbox("I consent to identity verification for this stated purpose")
                submit_verification = st.form_submit_button("Submit verification request")
            if submit_verification:
                if not consent or len(purpose.strip()) < 5:
                    st.error("Consent and a clear purpose are required.")
                else:
                    _, verify_error = request_api("POST", "/identity/verifications", payload={"identity_type": identity_type, "method": method, "purpose": purpose.strip(), "consent": True})
                    if verify_error:
                        st.error(verify_error)
                    else:
                        st.success("Verification request submitted for the configured provider or manual review.")
                    if not verify_error: st.rerun()
        with st.expander("Verify your phone number"):
            if st.button("Send phone verification code", key="start_phone_otp"):
                result, otp_error = request_api("POST", "/identity/mobile-otp", payload={"purpose": "PHONE_VERIFICATION"})
                if otp_error: st.error(otp_error)
                else:
                    st.session_state["mobile_otp_challenge_id"] = result.get("challenge_id")
                    st.info(f"Code request accepted through {result.get('delivery_mode', 'configured delivery')}.")
            challenge_id = st.session_state.get("mobile_otp_challenge_id")
            if challenge_id:
                with st.form("confirm_phone_otp"):
                    code = st.text_input("Six-digit phone verification code", max_chars=6, type="password")
                    confirm_phone = st.form_submit_button("Confirm phone")
                if confirm_phone:
                    result, otp_error = request_api("POST", "/identity/mobile-otp/confirm", payload={"challenge_id": challenge_id, "code": code})
                    if otp_error: st.error(otp_error)
                    else:
                        st.session_state.pop("mobile_otp_challenge_id", None)
                        if result.get("phone_verification_status") == "MOCK":
                            st.warning("The mock code was accepted for testing only. This phone is not genuinely verified and cannot satisfy Volunteer or NGO operational eligibility.")
                        elif result.get("phone_verification_status") == "PROVIDER" and result.get("genuine") is True:
                            st.success("Phone control was verified by the configured provider.")
                        else:
                            st.info("The code was accepted, but its verification provenance is not sufficient for operational eligibility.")
                        st.rerun()
    if st.button("Issue a short-lived ResQNet verification token", key="issue_identity_card"):
        result, card_error = request_api("POST", "/identity/cards", payload={"lifetime_seconds": 300})
        if card_error:
            st.warning(card_error)
        else:
            st.session_state["identity_card_token"] = result.get("qr_token")
            st.session_state["identity_card_expiry"] = result.get("expires_at")
            st.session_state["identity_card_summary"] = {"name": result.get("display_name"), "role": result.get("role"), "reference": result.get("public_reference_id"), "verification": result.get("verification_status")}
    card = st.session_state.get("identity_card_token")
    if card:
        summary = st.session_state.get("identity_card_summary") or {}
        with st.container(border=True):
            st.subheader("ResQNet platform identity card")
            st.write(f"{summary.get('name')} · {summary.get('role')} · {summary.get('reference')}")
            st.caption(f"Verification: {summary.get('verification')} · Expires: {st.session_state.get('identity_card_expiry')}")
            st.code(card, language=None)
            st.caption("This signed, short-lived verification token is not a government ID. It expires in five minutes and can be revoked.")
            if st.button("Revoke this token", key="revoke_identity_card"):
                _, revoke_error = request_api("POST", "/identity/cards/revoke", payload={"qr_token": card})
                if revoke_error: st.warning(revoke_error)
                else:
                    for key in ("identity_card_token", "identity_card_expiry", "identity_card_summary"):
                        st.session_state.pop(key, None)
                    st.success("Identity token revoked.")
                    st.rerun()
def _admin_identity_review() -> None:
    st.title("Identity verification review")
    st.caption("Only masked metadata is shown here. MOCK outcomes cannot be approved as genuine identity verification. A MANUAL approval attests to in-person document inspection and account-holder matching; it does not claim Aadhaar/UIDAI or provider authentication.")
    status_filter = st.selectbox("Identity review status", ["OPEN", "PENDING", "UNDER_REVIEW", "ON_HOLD", "VERIFIED", "REJECTED", "SUSPENDED"])
    search = st.text_input("Search by public reference", key="identity_review_search").casefold()
    rows, error = get_collection(f"/identity/admin/queue?status_filter={status_filter}")
    if error: st.warning(error); return
    if not rows: st.info("No identity verifications are awaiting review."); return
    rows = [item for item in rows if not search or search in str(item.get("user_reference_id", "")).casefold()]
    if not rows:
        st.info("No identity verifications match this search.")
        return
    for item in rows:
        with st.container(border=True):
            st.markdown(f"**{item.get('user_reference_id')}** · {item.get('role')} · {item.get('identity_type')}")
            st.write(f"Method: {item.get('method')} · Status: {item.get('status')} · Submitted: {item.get('submitted_at')}")
            if item.get("is_mock"):
                st.warning("Synthetic MOCK record. It cannot be marked VERIFIED.")
            if item.get("potential_duplicate"):
                st.warning("Provider subject duplicate signal requires careful review.")
            current_status = str(item.get("status") or "PENDING").upper()
            allowed = identity_review_options(current_status, is_mock=bool(item.get("is_mock")))
            if item.get("method") == "MANUAL" and current_status == "PENDING":
                st.info("This manual request is PENDING. First select ‘Move to under review’ and record that step. Once it is UNDER_REVIEW, the manual evidence attestation controls and VERIFIED decision become available. This is an in-person review; no Aadhaar API or Surepass call is required.")
            elif item.get("method") == "MANUAL" and current_status == "UNDER_REVIEW":
                st.info("This manual request is UNDER_REVIEW. After personally inspecting the original qualifying ID and matching its holder to the account, select VERIFIED and complete the explicit evidence attestation below. This does not claim Aadhaar/UIDAI or Surepass verification.")
            if not allowed:
                st.info("No review transition is available for this status.")
            else:
                with st.form(f"identity_review_{item['verification_id']}"):
                    decision = st.selectbox("Identity review decision", allowed, key=f"identity_state_{item['verification_id']}_{current_status}", format_func=review_action_label)
                    manual_evidence_type = None
                    manual_evidence_reviewed = False
                    if decision == "VERIFIED" and item.get("method") == "MANUAL" and not item.get("is_mock"):
                        evidence_options = (["ALTERNATIVE_GOVERNMENT_ID_IN_PERSON"] if item.get("identity_type") == "ALTERNATIVE" else ["GOVERNMENT_PHOTO_ID_IN_PERSON"])
                        manual_evidence_type = st.selectbox(
                            "Manual identity evidence inspected",
                            evidence_options,
                            format_func=lambda value: "Original government photo ID inspected in person" if value == "GOVERNMENT_PHOTO_ID_IN_PERSON" else "Original accepted alternative government ID inspected in person",
                            key=f"identity_evidence_{item['verification_id']}",
                        )
                        manual_evidence_reviewed = st.checkbox(
                            "I inspected the original document, matched its holder to this account, and recorded no document number or copy",
                            key=f"identity_evidence_confirm_{item['verification_id']}",
                        )
                    remarks = st.text_area("Review notes (do not include identity/contact numbers)", key=f"identity_remarks_{item['verification_id']}", max_chars=500)
                    submit = st.form_submit_button("Record review")
                if submit:
                    if len(remarks.strip()) < 5:
                        st.error("Add a review reason of at least five characters.")
                    elif decision == "VERIFIED" and item.get("method") == "MANUAL" and not manual_evidence_reviewed:
                        st.error("Confirm that you personally inspected the original qualifying identity evidence.")
                    else:
                        review_payload = {"status": decision, "remarks": remarks.strip()}
                        if decision == "VERIFIED" and item.get("method") == "MANUAL":
                            review_payload.update({"manual_evidence_reviewed": manual_evidence_reviewed, "manual_evidence_type": manual_evidence_type})
                        queue_review_decision(f"/identity/admin/verifications/{item['verification_id']}", review_payload,
                                              subject=item.get("user_reference_id") or "Identity submission", decision=decision)
            history, history_error = request_api("GET", f"/identity/admin/verifications/{item['verification_id']}/events")
            with st.expander("Identity review history"):
                if history_error: st.info(history_error)
                elif history: render_record_table(history)
                else: st.info("No review decisions have been recorded yet.")
    render_review_confirmation()


def _admin_fraud_review() -> None:
    st.title("Fraud and duplicate review")
    st.caption("Signals are advisory and do not reject, cancel, or lower the priority of an emergency request.")
    review_status = st.selectbox("Queue status", ["PENDING", "INVESTIGATE", "CLEARED", "CONFIRMED"])
    rows, error = get_collection(f"/relief-requests/admin/fraud-reviews?review_status={review_status}")
    if error: st.warning(error); return
    if not rows: st.info("No cases are present in this review queue."); return
    render_record_table(rows)
    selected = st.selectbox("Review case", rows, format_func=lambda x: f"{x.get('request_reference')} · score {x.get('risk_score')} · {x.get('status')}")
    st.write("Signals: " + ", ".join(selected.get("reason_codes") or []))
    with st.form("fraud_case_review"):
        outcome = st.selectbox("Review outcome", ["CLEARED", "CONFIRMED", "INVESTIGATE"])
        remarks = st.text_area("Reviewer remarks", max_chars=1000)
        submit = st.form_submit_button("Save review outcome")
    if submit:
        if len(remarks.strip()) < 5:
            st.error("Enter a brief review reason of at least five characters.")
        else:
            _, review_error = request_api("PATCH", f"/relief-requests/admin/fraud-reviews/{selected['review_id']}", payload={"status": outcome, "remarks": remarks.strip()})
            if review_error:
                st.error(review_error)
            else:
                st.success("Fraud review outcome recorded.")
            if not review_error: st.rerun()
    request_id = selected.get("request_id")
    if request_id:
        with st.expander("Review deterministic priority override"):
            with st.form("fraud_priority_override"):
                new_priority = st.selectbox("Emergency priority", ["CRITICAL", "HIGH", "MEDIUM", "LOW"])
                reason = st.text_area("Justification", max_chars=500)
                override = st.form_submit_button("Record priority override")
            if override:
                if len(reason.strip()) < 5:
                    st.error("Provide a priority justification of at least five characters.")
                else:
                    _, priority_error = request_api("PATCH", f"/relief-requests/{request_id}/priority", payload={"priority": new_priority, "justification": reason.strip()})
                    if priority_error:
                        st.error(priority_error)
                    else:
                        st.success("Priority override recorded with justification.")


def _admin_emergency_reports() -> None:
    st.title("Emergency report review")
    st.caption("Review emergency reports independently of normal disaster eligibility. A report does not dispatch emergency services.")
    rows, error = get_collection("/emergency-reports/admin/queue")
    if error:
        st.warning(error)
        return
    if not rows:
        st.info("No emergency reports are awaiting review.")
        return
    selected = st.selectbox("Report", rows, format_func=lambda x: f"{x.get('public_reference_id')} · {x.get('report_type')} · {x.get('status')}")
    detail, detail_error = request_api("GET", f"/emergency-reports/admin/{selected['id']}")
    if detail_error:
        st.warning(detail_error)
        return
    st.write(f"**Status:** {detail.get('status')} · **Area:** {detail.get('district') or detail.get('city') or 'Not provided'}")
    st.write(detail.get("description") or "No description was provided.")
    st.caption(f"Location: {detail.get('location') or 'Not provided'} · Zone {detail.get('zone') or 'UNKNOWN'} · Eligibility {detail.get('eligibility_outcome') or 'MANUAL_REVIEW_REQUIRED'}")
    choices = {"RECEIVED": ["UNDER_REVIEW", "REFERRED", "CLOSED"], "UNDER_REVIEW": ["REFERRED", "RESOLVED", "CLOSED"], "REFERRED": ["UNDER_REVIEW", "RESOLVED", "CLOSED"], "RESOLVED": ["CLOSED"]}.get(detail.get("status"), [])
    if choices:
        with st.form(f"emergency_report_review_{selected['id']}"):
            target = st.selectbox("Review status", choices)
            reason = st.text_input("Review reason (optional)", max_chars=500)
            submit = st.form_submit_button("Record review")
        if submit:
            _, update_error = request_api("PATCH", f"/emergency-reports/admin/{selected['id']}/status", payload={"status": target, "reason": reason.strip() or None})
            if update_error:
                st.error(update_error)
            else:
                st.success("Emergency report review recorded.")
            if not update_error: st.rerun()


def _volunteer_availability() -> None:
    st.title("Disaster availability")
    profile, profile_error = request_api("GET", "/volunteers/me")
    if profile_error:
        st.warning(profile_error)
    elif isinstance(profile, dict):
        st.caption(
            "Eligibility status · "
            f"Profile: {profile.get('verification_status', 'unknown')} · "
            f"Identity: {profile.get('identity_verification_status', 'unknown')} "
            f"({'genuine' if profile.get('identity_verified_genuine') else 'not confirmed genuine'}) · "
            f"Phone: {profile.get('phone_verification_status', 'unknown')} · "
            f"Readiness: {profile.get('operational_readiness_status', 'unknown')} · "
            f"Overall availability: {profile.get('availability_status', 'unknown')}"
        )
        if (profile.get("verification_status") != "VERIFIED"
                or profile.get("operational_readiness_status") != "READY"):
            st.info(
                "To declare disaster-specific availability, first complete genuine identity and phone review, "
                "then receive Administrator approval. After approval, set overall availability to Available "
                "under Skills and qualifications, then return here to submit the disaster-specific declaration."
            )
        elif profile.get("availability_status") != "AVAILABLE":
            st.info(
                "Your profile is approved and ready. First set overall availability to Available under "
                "Skills and qualifications, then submit a disaster-specific declaration here."
            )
    disasters, error = get_collection("/disasters/")
    if error:
        st.warning(error)
        return
    eligible_disasters = [x for x in (disasters or []) if x.get("status") in {"ACTIVE", "RESPONSE"}]
    if not eligible_disasters:
        st.info("No active disaster is currently accepting availability declarations.")
        return
    with st.form("volunteer_availability"):
        chosen = st.selectbox("Disaster", eligible_disasters, format_func=lambda x: f"{x.get('event_name')} · {x.get('public_reference_id')}")
        areas = st.text_input("Operational area", help="Enter the area approved for your volunteer profile.")
        skills = st.multiselect("Relevant skills", ["First Aid", "Medical Support", "Search and Rescue", "Food Distribution", "Shelter Support", "Transportation", "Communication"])
        capacity = st.number_input("People you can support", min_value=1, max_value=20, value=1)
        available = st.checkbox("I am available for this operation")
        submit = st.form_submit_button("Save availability")
    if submit:
        payload = {"disaster_id": chosen["id"], "operational_area": {"area": areas.strip()} if areas.strip() else {}, "skills": skills, "capacity": int(capacity)}
        if available:
            result, error = request_api("POST", "/volunteers/me/disaster-availability", payload=payload)
        else:
            existing, _ = get_collection("/volunteers/me/disaster-availability")
            declared = next((row for row in (existing or []) if row.get("disaster_id") == chosen["id"]), None)
            if declared:
                result, error = request_api("PATCH", f"/volunteers/me/disaster-availability/{chosen['id']}", payload={"status": "UNAVAILABLE"})
            else:
                result, error = None, None
                st.info("No availability was declared. Select the availability checkbox to submit an offer to participate.")
        if error: st.error(error)
        elif available or result: st.success("Disaster-specific availability saved. The backend checks verification and assignment eligibility.")
    rows, rows_error = get_collection("/volunteers/me/disaster-availability")
    if rows_error:
        st.caption(rows_error)
    elif rows:
        st.subheader("Your declarations")
        render_record_table(rows)


def _assignments() -> None:
    rows = _show_records("My assignments", "/allocations/assignments/me", empty="No assignments are available.")
    if not rows:
        return
    active = [x for x in rows if x.get("status") in {"OFFERED", "ASSIGNED", "ACCEPTED", "IN_PROGRESS"}]
    if active:
        assignment = st.selectbox("Assignment", active, format_func=lambda x: f"{x.get('public_reference_id', x.get('id'))} · {x.get('status')}")
        status = assignment.get("status")
        if status == "ASSIGNED":
            col1, col2 = st.columns(2)
            for col, action in ((col1, "accept"), (col2, "decline")):
                if col.button(action.title(), key=f"assignment_{action}"):
                    decision = {"reason": "Unable to participate in this assignment."} if action == "decline" else {}
                    _, error = request_api("POST", f"/allocations/assignments/{assignment['id']}/{action}", payload=decision)
                    if error:
                        st.error(error)
                    else:
                        st.rerun()
        if status == "ACCEPTED":
            if st.button("Start assignment", key=f"assignment_start_{assignment['id']}", type="primary"):
                _, error = request_api("POST", f"/allocations/assignments/{assignment['id']}/start")
                if error:
                    st.error(error)
                else:
                    st.rerun()
        if status in {"ACCEPTED", "IN_PROGRESS"}:
            with st.form("assignment_progress"):
                note = st.text_area("Progress note", max_chars=2000)
                blocked = st.checkbox("Operation is blocked")
                submit = st.form_submit_button("Record progress")
            if submit:
                result, error = request_api("POST", f"/allocations/assignments/{assignment['id']}/progress", payload={"progress_type": "BLOCKED" if blocked else "UPDATE", "note": note.strip(), "details": {}})
                if error:
                    st.error(error)
                else:
                    st.success("Progress recorded.")


def _show_ngo_eligibility(organization: dict | None, error: str | None) -> bool:
    if error or not isinstance(organization, dict):
        return False
    identity_method = organization.get("representative_identity_verification_method") or "not recorded"
    if organization.get("representative_identity_verification_is_mock"):
        identity_method += " (MOCK — not genuine)"
    st.caption(
        "Eligibility · "
        f"Approval: {organization.get('verification_status', 'unknown')} · "
        f"Representative identity: {organization.get('identity_verification_status', 'unknown')} ({identity_method}) · "
        f"Representative phone: {organization.get('representative_phone_verification_status', 'unknown')} · "
        f"Organization contact phone: {organization.get('contact_verification_status', 'unknown')} · "
        f"Registration: {organization.get('registration_verification_status', 'unknown')}"
    )
    blockers = organization.get("operational_eligibility_missing") or []
    safe_reasons = [SAFE_ORGANIZATION_ELIGIBILITY[code] for code in blockers
                    if isinstance(code, str) and code in SAFE_ORGANIZATION_ELIGIBILITY]
    if safe_reasons:
        st.info("Operations require these steps: " + " ".join(safe_reasons))
    if "ORGANIZATION_REGISTRATION_REVIEW_REQUIRED" in blockers:
        st.caption(
            "Next step: keep the organization’s registration number and issuing authority accurate in My profile. "
            "An Administrator must separately review qualifying registration evidence before operational approval. "
            "Representative identity verification alone does not enable inventory, vehicle, or offer operations."
        )
    return not bool(blockers)


def _ngo_operations(page: str) -> None:
    if page == "Inventory and vehicles":
        st.title("Organization inventory and vehicles")
        organization, organization_error = request_api("GET", "/organizations/me")
        inventory, inv_error = get_collection("/inventory/me")
        vehicles, veh_error = get_collection("/vehicles/me")
        can_operate = _show_ngo_eligibility(organization, organization_error)
        if inv_error: st.warning(inv_error)
        elif inventory: render_record_table(inventory)
        else: st.info("No inventory is registered.")
        if veh_error: st.warning(veh_error)
        elif vehicles: render_record_table(vehicles)
        else: st.info("No vehicles are registered.")
        if can_operate:
            with st.expander("Add an inventory item"):
                st.caption("Use the verified resource catalog ID assigned by ResQNet.")
                with st.form("ngo_inventory_create"):
                    resource_id = st.number_input("Resource catalog ID", min_value=1, step=1)
                    quantity = st.number_input("Quantity available", min_value=0, step=1)
                    storage = st.text_input("Storage location")
                    submit = st.form_submit_button("Register stock")
                if submit:
                    result, error = request_api("POST", "/inventory/me", payload={"organization_id": organization["id"], "resource_id": int(resource_id), "available_quantity": int(quantity), "storage_location": storage or "Unspecified"})
                    if error:
                        st.error(error)
                    else:
                        st.success("Inventory saved.")
            with st.expander("Register a vehicle"):
                with st.form("ngo_vehicle_create"):
                    kind = st.text_input("Vehicle type")
                    seats = st.number_input("Seating capacity", min_value=1, step=1)
                    cargo = st.number_input("Cargo capacity (kg)", min_value=0.0, step=10.0)
                    submit = st.form_submit_button("Register vehicle")
                if submit:
                    result, error = request_api("POST", "/vehicles/", payload={"organization_id": organization.get("id"), "vehicle_type": kind.strip(), "seating_capacity": int(seats), "cargo_capacity_kg": cargo})
                    if error:
                        st.error(error)
                    else:
                        st.success("Vehicle registration submitted.")
        else:
            st.info("Inventory and vehicle registration become available after all organization eligibility reviews are complete.")
    elif page == "Support offers":
        st.title("Disaster support offers")
        disasters, error = get_collection("/disasters/")
        if error: st.warning(error); return
        active = [d for d in (disasters or []) if d.get("status") in {"ACTIVE", "RESPONSE"}]
        if not active:
            st.info("No eligible active disaster is accepting offers.")
            return
        inventory, _ = get_collection("/inventory/me")
        vehicles, _ = get_collection("/vehicles/me")
        organization, organization_error = request_api("GET", "/organizations/me")
        can_operate = _show_ngo_eligibility(organization, organization_error)
        all_shelters, _ = get_collection("/shelters/")
        owned_shelters = [x for x in (all_shelters or []) if organization and x.get("organization_id") == organization.get("id")]
        if not can_operate:
            st.info("Support offers become available after all organization eligibility reviews are complete.")
            offers, offer_error = get_collection("/organizations/me/offers")
            if offer_error: st.warning(offer_error)
            elif offers: render_record_table(offers)
            else: st.info("No disaster support offers have been recorded for this organization.")
            return
        with st.form("ngo_offer"):
            disaster = st.selectbox("Disaster", active, format_func=lambda d: f"{d.get('event_name')} · {d.get('public_reference_id')}")
            offer_type = st.selectbox("Offer type", ["Inventory", "Vehicle", "Shelter", "Volunteer capacity"])
            item_id = None
            volunteer_capacity = 0
            quantity = 1
            if offer_type == "Inventory":
                choices = inventory or []
                if choices:
                    chosen = st.selectbox("Inventory record", choices, format_func=lambda x: f"Stock #{x.get('id')} · available {x.get('available_quantity')}")
                    item_id = chosen.get("id")
                    quantity = st.number_input("Offer quantity", min_value=1, max_value=max(1, int(chosen.get("available_quantity", 1))), value=1)
                else:
                    st.info("Register stock before making an inventory offer.")
            elif offer_type == "Vehicle":
                choices = [x for x in (vehicles or []) if x.get("availability_status") == "AVAILABLE"]
                if choices:
                    item_id = st.selectbox("Vehicle", choices, format_func=lambda x: f"{x.get('vehicle_type')} · {x.get('id')}").get("id")
                else:
                    st.info("No available registered vehicle was returned.")
            elif offer_type == "Shelter":
                choices = [x for x in owned_shelters if x.get("status") == "ACTIVE" and x.get("operational_status") == "OPERATIONAL" and x.get("operationally_suitable")]
                if choices:
                    chosen_shelter = st.selectbox("Suitable organization shelter", choices, format_func=lambda x: f"{x.get('name')} · available {max(0, x.get('total_capacity', 0) - x.get('current_occupancy', 0) - x.get('reserved_occupancy', 0))}")
                    item_id = chosen_shelter.get("id")
                    quantity = st.number_input("People capacity to offer", min_value=1, max_value=max(1, int(chosen_shelter.get("total_capacity", 1) - chosen_shelter.get("current_occupancy", 0) - chosen_shelter.get("reserved_occupancy", 0))), value=1)
                else:
                    st.info("No active and administrator-approved suitable shelter is available for this organization.")
            else:
                volunteer_capacity = st.number_input("Volunteer capacity", min_value=1, max_value=10000, value=1)
            area = st.text_input("Operational area")
            submit = st.form_submit_button(
                "Submit offer",
                disabled=bool(organization_error or not organization or organization.get("operational_eligibility_missing")),
            )
        if submit:
            payload = {"disaster_id": disaster["id"], "inventory_id": item_id if offer_type == "Inventory" else None, "vehicle_id": item_id if offer_type == "Vehicle" else None, "shelter_id": item_id if offer_type == "Shelter" else None, "volunteer_capacity": int(volunteer_capacity), "quantity": int(quantity), "operational_area": {"area": area.strip()} if area.strip() else {}}
            if offer_type in {"Inventory", "Vehicle", "Shelter"} and item_id is None:
                st.error("Select an eligible resource before submitting the offer.")
                return
            if organization_error:
                st.error("Organization ownership could not be verified.")
                return
            slot = f"support_offer_{disaster['id']}"
            payload["idempotency_key"] = _stable_action_key(slot, payload)
            result, error = request_api("POST", "/organizations/me/offers", payload=payload)
            if error:
                st.error(error)
            else:
                _clear_action_key(slot)
                st.success(f"Offer submitted · {result.get('public_reference_id', 'Reference available in offer list')}")
        offers, offer_error = get_collection("/organizations/me/offers")
        if offer_error: st.warning(offer_error)
        elif offers: render_record_table(offers)
        else: st.info("No disaster support offers have been recorded for this organization.")
    else:
        st.title("Affiliated volunteers")
        rows, error = get_collection("/organizations/me/affiliations")
        if error: st.warning(error)
        elif not rows: st.info("No volunteer affiliation requests are available.")
        else:
            render_record_table(rows)
            pending = [row for row in rows if row.get("status") == "CONSENTED"]
            for row in pending:
                with st.container(border=True):
                    st.write(f"Volunteer {row.get('volunteer_reference')} · {row.get('verification_status')} · {row.get('operational_readiness_status')}")
                    if st.button("Approve affiliation", key=f"approve_affiliation_{row['affiliation_id']}"):
                        _, approve_error = request_api("POST", f"/organizations/me/affiliations/{row['affiliation_id']}/approve")
                        if approve_error:
                            st.error(approve_error)
                        else:
                            st.success("Affiliation approved.")
                        if not approve_error: st.rerun()


def _admin_overview() -> None:
    render_command_center(st.session_state.get("user") or {})
    st.subheader("Operational queues")
    for label, endpoint in (("Pending approvals", "/approvals/pending"), ("Fraud review", "/relief-requests/admin/fraud-reviews"), ("Emergency reports", "/emergency-reports/admin/queue")):
        rows, error = get_collection(endpoint)
        with st.expander(f"{label} · {'Unavailable' if error else len(rows or [])}"):
            if error: st.info(error)
            elif rows: render_record_table(rows[:20])
            else: st.info("No records in this queue.")
    st.warning("No AI proposal executes until an authorized human decision is recorded. Dispatch remains a separate administrator operation.")


def _admin_disasters() -> None:
    st.title("Disaster management")
    st.page_link("pages/08_Disaster_Relief_Map.py", label="Open disaster and operational map")
    with st.expander("Create a disaster draft", expanded=True):
        with st.form("admin_disaster_create"):
            name = st.text_input("Disaster name")
            kind = st.text_input("Disaster type")
            location = st.text_input("Affected location")
            state = st.text_input("State")
            district = st.text_input("District")
            severity = st.selectbox("Severity", ["LOW", "MEDIUM", "HIGH", "CRITICAL"])
            description = st.text_area("Description")
            started = st.date_input("Start date")
            end_date = st.date_input("Expected end date")
            categories = st.multiselect("Supported relief categories", ["FOOD", "DRINKING_WATER", "MEDICAL_ASSISTANCE", "EMERGENCY_RESCUE", "EVACUATION", "TEMPORARY_SHELTER", "TRANSPORTATION", "CLOTHING", "ESSENTIAL_MEDICINES", "SANITATION_SUPPLIES", "OTHER_ESSENTIAL_ASSISTANCE"])
            submit = st.form_submit_button("Save draft")
        if submit:
            payload = {"event_name": name.strip(), "disaster_type": kind.strip(), "affected_location": location.strip(), "state": state.strip() or None, "district": district.strip() or None, "severity": severity, "description": description.strip() or None, "started_at": datetime.combine(started, datetime.min.time(), tzinfo=timezone.utc).isoformat(), "expected_end_at": datetime.combine(end_date, datetime.min.time(), tzinfo=timezone.utc).isoformat(), "supported_relief_categories": categories}
            result, error = request_api("POST", "/disasters/", payload=payload)
            if error:
                st.error(error)
            else:
                st.success(f"Draft created · {result.get('public_reference_id', '')}")
    rows, error = get_collection("/disasters/")
    if error: st.warning(error); return
    if not rows: st.info("No disaster records are available."); return
    render_record_table(rows)
    selected = st.selectbox("Manage disaster", rows, format_func=lambda d: f"{d.get('event_name')} · {d.get('public_reference_id')} · {d.get('status')}")
    if selected:
        if st.session_state.get("admin_zone_disaster_id") != selected["id"]:
            st.session_state["admin_zone_disaster_id"] = selected["id"]
            st.session_state["admin_zone_latitude"] = selected.get("latitude")
            st.session_state["admin_zone_longitude"] = selected.get("longitude")
        with st.expander("Choose the disaster epicentre", expanded=selected.get("latitude") is None):
            if st.session_state.get("low_bandwidth"):
                st.info("Low-bandwidth mode hides map tiles. Enter the administrator-confirmed coordinates below or turn low-bandwidth mode off to select a point on the map.")
            else:
                center = [selected["latitude"], selected["longitude"]] if selected.get("latitude") is not None and selected.get("longitude") is not None else [20.5937, 78.9629]
                epicentre_map = folium.Map(location=center, zoom_start=9 if selected.get("latitude") is not None else 5, control_scale=True, tiles="OpenStreetMap")
                if selected.get("latitude") is not None and selected.get("longitude") is not None:
                    folium.Marker(center, tooltip="Current configured epicentre").add_to(epicentre_map)
                click = st_folium(epicentre_map, height=350, returned_objects=["last_clicked"], key=f"admin_epicentre_map_{selected['id']}")
                point = (click or {}).get("last_clicked")
                if isinstance(point, dict) and point.get("lat") is not None and point.get("lng") is not None:
                    new_lat, new_lon = float(point["lat"]), float(point["lng"])
                    if (st.session_state.get("admin_zone_latitude"), st.session_state.get("admin_zone_longitude")) != (new_lat, new_lon):
                        st.session_state["admin_zone_latitude"] = new_lat
                        st.session_state["admin_zone_longitude"] = new_lon
                st.caption("Map tiles © OpenStreetMap contributors. Click the map to set the epicentre; verify the selected point before saving.")
        with st.form("disaster_severity"):
            severity = st.selectbox("Severity", ["LOW", "MEDIUM", "HIGH", "CRITICAL"], index=["LOW", "MEDIUM", "HIGH", "CRITICAL"].index(selected.get("severity", "LOW")))
            save_severity = st.form_submit_button("Update severity")
        if save_severity:
            _, error = request_api("PATCH", f"/disasters/{selected['id']}/severity", payload={"severity": severity})
            if error:
                st.error(error)
            else:
                st.success("Severity updated.")
        with st.form(f"disaster_categories_{selected['id']}"):
            supported_categories = st.multiselect(
                "Supported relief categories",
                ["FOOD", "DRINKING_WATER", "MEDICAL_ASSISTANCE", "EMERGENCY_RESCUE", "EVACUATION", "TEMPORARY_SHELTER", "TRANSPORTATION", "CLOTHING", "ESSENTIAL_MEDICINES", "SANITATION_SUPPLIES", "OTHER_ESSENTIAL_ASSISTANCE"],
                default=selected.get("supported_relief_categories") or [],
            )
            save_categories = st.form_submit_button("Update supported assistance")
        if save_categories:
            _, error = request_api("PUT", f"/disasters/{selected['id']}", payload={"supported_relief_categories": supported_categories})
            if error:
                st.error(error)
            else:
                st.success("Supported assistance categories updated.")
                st.rerun()
        try:
            current_expected_end = datetime.fromisoformat(
                str(selected.get("expected_end_at", "")).replace("Z", "+00:00")
            ).date()
        except (TypeError, ValueError):
            current_expected_end = date.today() + timedelta(days=7)
        minimum_expected_end = date.today() + timedelta(days=1)
        proposed_expected_end = max(current_expected_end, minimum_expected_end)
        with st.form(f"disaster_operating_window_{selected['id']}"):
            expected_end_date = st.date_input(
                "Expected end date",
                value=proposed_expected_end,
                min_value=minimum_expected_end,
                help="Use this to extend the response window for an active disaster. The server still validates the lifecycle and dates.",
            )
            save_operating_window = st.form_submit_button("Update expected end date")
        if save_operating_window:
            end_of_day_utc = datetime.combine(
                expected_end_date, time.max, tzinfo=timezone.utc
            )
            _, error = request_api(
                "PUT",
                f"/disasters/{selected['id']}",
                payload={"expected_end_at": end_of_day_utc.isoformat()},
            )
            if error:
                st.error(error)
            else:
                st.success("Expected end date updated.")
                st.rerun()
        with st.form("disaster_instructions"):
            instructions = st.text_area("Emergency instructions", value=selected.get("emergency_instructions") or "", max_chars=5000)
            save_instructions = st.form_submit_button("Publish instructions")
        if save_instructions:
            if not instructions.strip():
                st.error("Enter the official instructions to publish.")
            else:
                _, error = request_api("PATCH", f"/disasters/{selected['id']}/instructions", payload={"instructions": instructions.strip()})
                if error:
                    st.error(error)
                else:
                    st.success("Emergency instructions published.")
        with st.expander("Add an affected administrative area"):
            with st.form("disaster_affected_area"):
                area_name = st.text_input("Area name")
                area_severity = st.selectbox("Area severity", ["LOW", "MEDIUM", "HIGH", "CRITICAL"])
                area_state = st.text_input("State", value=selected.get("state") or "")
                area_district = st.text_input("District", value=selected.get("district") or "")
                area_city = st.text_input("City or town")
                area_mandal = st.text_input("Mandal")
                area_village = st.text_input("Village")
                area_ward = st.text_input("Ward")
                area_locality = st.text_input("Locality")
                area_pin = st.text_input("PIN code")
                add_area = st.form_submit_button("Add area")
            if add_area:
                payload = {"name": area_name.strip(), "severity": area_severity, "state": area_state.strip(), "district": area_district.strip(), "city": area_city.strip() or None, "mandal": area_mandal.strip() or None, "village": area_village.strip() or None, "ward": area_ward.strip() or None, "locality": area_locality.strip() or None, "postal_code": area_pin.strip() or None}
                _, error = request_api("POST", f"/disasters/{selected['id']}/affected-areas", payload=payload)
                if error:
                    st.error(error)
                else:
                    st.success("Affected administrative area added.")
        with st.form("disaster_zones"):
            lat = st.number_input("Epicentre latitude", min_value=-90.0, max_value=90.0, value=st.session_state.get("admin_zone_latitude"), format="%.6f", key="admin_zone_latitude", help="Set or verify the administrator-confirmed epicentre.")
            lon = st.number_input("Epicentre longitude", min_value=-180.0, max_value=180.0, value=st.session_state.get("admin_zone_longitude"), format="%.6f", key="admin_zone_longitude", help="Set or verify the administrator-confirmed epicentre.")
            red, yellow, green = st.columns(3)
            red_radius = red.number_input("Red radius km", min_value=0.1, max_value=500.0, value=selected.get("red_radius_km"), help="Set an operational value; no preset boundary is assumed.")
            yellow_radius = yellow.number_input("Yellow radius km", min_value=0.1, max_value=500.0, value=selected.get("yellow_radius_km"), help="Must exceed the Red radius.")
            green_radius = green.number_input("Green radius km", min_value=0.1, max_value=500.0, value=selected.get("green_radius_km"), help="Must exceed the Yellow radius.")
            reason = st.text_input("Reason for zone configuration", max_chars=500)
            save_zone = st.form_submit_button("Save zone configuration")
        if save_zone:
            if lat is None or lon is None or red_radius is None or yellow_radius is None or green_radius is None:
                st.error("Set an actual epicentre and all three radii before saving.")
                return
            if len(reason.strip()) < 5:
                st.error("Explain the zone change in at least five characters before saving.")
                return
            result, error = request_api("PUT", f"/disasters/{selected['id']}/zones", payload={"latitude": lat, "longitude": lon, "red_radius_km": red_radius, "yellow_radius_km": yellow_radius, "green_radius_km": green_radius, "reason": reason.strip()})
            if error:
                st.error(error)
            else:
                st.success("Zone configuration saved as a new version.")
        with st.form("disaster_transition"):
            target = st.selectbox("Lifecycle status", ["DRAFT", "ACTIVE", "RESPONSE", "RECOVERY", "CLOSED"])
            reason_status = st.text_input("Transition reason")
            confirm = st.checkbox("I confirm this lifecycle change")
            update = st.form_submit_button("Apply lifecycle transition")
        if update:
            if target != "DRAFT" and not confirm:
                st.error("Confirm the lifecycle transition before applying it.")
            else:
                result, error = request_api("PATCH", f"/disasters/{selected['id']}/status", payload={"status": target, "reason": reason_status.strip() or None})
                if error:
                    st.error(error)
                else:
                    st.success(f"Disaster status updated to {target}.")
        history, history_error = request_api("GET", f"/disasters/{selected['id']}/configuration-history")
        if history_error: st.caption(history_error)
        elif history: render_record_table(history)


def render_portal_view(role: str, page: str, user: dict) -> None:
    if role == "CITIZEN":
        if page == "Overview": render_dashboard(user)
        elif page == "Active disasters": _disasters(role)
        elif page == "Disaster map": st.page_link("pages/08_Disaster_Relief_Map.py", label="Open disaster map")
        elif page == "Request relief":
            st.title("Request relief")
            st.caption("Choose a relevant active disaster and confirm the incident location. If normal eligibility does not apply, use Emergency SOS.")
            st.page_link("pages/01_Relief_Requests.py", label="Open relief request form", icon="🆘")
        elif page == "Emergency SOS": _emergency_sos()
        elif page == "My requests": _citizen_requests()
        elif page == "Nearby shelters": _show_records("Nearby shelters", "/shelters/", empty="No shelters are available.")
        elif page == "AI Safety Assistant": render_chatbot(role, user)
        elif page == "Notifications": _notifications()
        elif page == "Digital identity": _identity(role)
        else: _profile(role)
    elif role == "VOLUNTEER":
        if page == "Overview": render_dashboard(user)
        elif page == "Active disasters": _disasters(role)
        elif page == "Skills and qualifications": st.page_link("pages/03_Volunteer_Management.py", label="Open your volunteer profile")
        elif page == "Availability": _volunteer_availability()
        elif page == "My assignments": _assignments()
        elif page == "AI Field Assistant": render_chatbot(role, user)
        elif page == "Notifications": _notifications()
        elif page == "Digital identity": _identity(role)
        else: _profile(role)
    elif role == "NGO":
        if page == "Overview": render_dashboard(user)
        elif page == "Active disasters": _disasters(role)
        elif page in {"Inventory and vehicles", "Support offers", "Affiliated volunteers"}: _ngo_operations(page)
        elif page == "Assignments and delivery": _assignments()
        elif page == "AI NGO Assistant": render_chatbot(role, user)
        elif page == "Notifications": _notifications()
        elif page == "Digital identity": _identity(role)
        else: _profile(role)
    elif role == "ADMIN":
        if page == "Overview": _admin_overview()
        elif page == "Disasters": _admin_disasters()
        elif page == "Disaster map": st.page_link("pages/08_Disaster_Relief_Map.py", label="Open disaster map")
        elif page == "Citizens and organizations": st.page_link("pages/09_Admin_Management.py", label="Open account and organization management")
        elif page == "Volunteer management": st.page_link("pages/03_Volunteer_Management.py", label="Open volunteer directory and verification")
        elif page == "Resources and inventory": st.page_link("pages/04_Resource_Management.py", label="Open resource and inventory management")
        elif page == "Shelters": st.page_link("pages/02_Shelter_Management.py", label="Open shelter operations")
        elif page == "Relief requests": st.page_link("pages/01_Relief_Requests.py", label="Open request queue")
        elif page == "Emergency reports": _admin_emergency_reports()
        elif page == "AI Supervisor": st.page_link("pages/05_AI_Supervisor.py", label="Open AI Supervisor")
        elif page == "Human approvals": st.page_link("pages/06_Human_Approvals.py", label="Open human approval center")
        elif page == "Allocations and dispatch": st.page_link("pages/07_Allocation_Tracking.py", label="Open authorized allocation tracking")
        elif page == "Identity review": _admin_identity_review()
        elif page == "Fraud review": _admin_fraud_review()
        elif page == "Documents and knowledge base": st.page_link("pages/10_Documents_RAG.py", label="Open administrator knowledge base")
        elif page == "AI Copilot": render_chatbot(role, user)
        elif page == "Monitoring and audit":
            st.title("Monitoring and audit")
            _show_records("Agent runs", "/agent-runs/", empty="No agent run records are available.")
            _show_records("Audit events", "/audit-logs/", empty="No audit events are available.")
        elif page == "Notifications": _notifications()
        elif page == "Settings": _profile(role)
        else: _profile(role)


def _profile(role: str) -> None:
    if role == "ADMIN" and st.session_state.pop("admin_recovery_clear_inputs", False):
        st.session_state.pop("admin_recovery_current_password", None)
        st.session_state.pop("admin_recovery_mfa_code", None)
        st.session_state.pop("admin_recovery_confirm_replace", None)
    st.title("Administrator Settings" if role == "ADMIN" else "My profile")
    profile, error = request_api("GET", "/users/me")
    if error:
        st.warning(error)
        return
    if role == "ADMIN":
        st.subheader("Security")
        st.caption("Replace recovery codes only when you can securely save the new set. The current password and a fresh, unused authenticator code are required. Existing codes become invalid when replacement succeeds.")
        replacement_codes = st.session_state.get("admin_recovery_codes_once")
        if isinstance(replacement_codes, list) and replacement_codes and all(isinstance(code, str) and code for code in replacement_codes):
            st.success("Recovery codes replaced. Save this new set now; it will not be available again after you dismiss it.")
            st.code("\n".join(replacement_codes), language=None)
            if st.button("I saved the new recovery codes", type="primary", key="admin_recovery_codes_saved_button"):
                st.session_state.pop("admin_recovery_codes_once", None)
                st.session_state["admin_recovery_codes_saved_flash"] = True
                st.rerun()
        else:
            if st.session_state.pop("admin_recovery_codes_saved_flash", False):
                st.success("New recovery codes saved in this session. Previous codes are invalid.")
            action_error = st.session_state.pop("admin_recovery_replacement_error", None)
            if action_error:
                st.error(action_error)
            with st.form("admin_recovery_code_replacement_form"):
                current_password = st.text_input("Current Administrator password", type="password", key="admin_recovery_current_password")
                mfa_code = st.text_input("Fresh authenticator code", type="password", max_chars=6, key="admin_recovery_mfa_code")
                confirm_replace = st.checkbox("I understand that all existing recovery codes will be invalidated.", key="admin_recovery_confirm_replace")
                replace_codes = st.form_submit_button("Replace recovery codes", type="primary")
            if replace_codes:
                st.session_state["admin_recovery_clear_inputs"] = True
                if not current_password or not mfa_code or not confirm_replace:
                    st.session_state["admin_recovery_replacement_error"] = "Enter your current password, a fresh authenticator code, and confirm replacement."
                    st.rerun()
                result, replace_error = request_api(
                    "POST",
                    "/auth/admin/recovery-codes/replace",
                    payload={"current_password": current_password, "mfa_code": mfa_code, "confirm_replacement": True},
                )
                if replace_error:
                    st.session_state["admin_recovery_replacement_error"] = replace_error
                elif isinstance(result, dict) and isinstance(result.get("recovery_codes"), list) and result["recovery_codes"]:
                    st.session_state["admin_recovery_codes_once"] = result["recovery_codes"]
                else:
                    st.session_state["admin_recovery_replacement_error"] = "Replacement could not be confirmed. Contact the authorized operator before retrying."
                st.rerun()
    st.write(f"**{profile.get('full_name', 'ResQNet user')}**")
    st.caption(f"{role} · {profile.get('public_reference_id') or 'Reference unavailable'}")
    st.write(f"Email: {profile.get('email', 'Not available')}")
    st.write(f"Phone: {profile.get('phone', 'Not available')}")
    st.subheader("Accessibility and data use")
    current_preference = bool((profile.get("preferences") or {}).get("low_bandwidth_mode", False))
    with st.form("user_low_bandwidth_preference"):
        low_bandwidth = st.checkbox("Low-bandwidth mode", value=current_preference,
                                    help="Reduces map tiles and decorative visual loading. Emergency reporting and essential information remain available.")
        save_preference = st.form_submit_button("Save preference")
    if save_preference:
        _, preference_error = request_api("PATCH", "/users/me/preferences", payload={"low_bandwidth_mode": low_bandwidth})
        if preference_error:
            st.error(preference_error)
        else:
            st.success("Preference saved for this account.")
        if not preference_error:
            st.session_state["low_bandwidth"] = low_bandwidth
    if role == "CITIZEN":
        detail, detail_error = request_api("GET", "/citizens/me")
        if detail_error == "The requested record was not found or is not available to this account.":
            st.info("Complete your Citizen profile to add residential details. Emergency SOS remains available.")
        elif detail_error: st.caption(detail_error)
        elif detail:
            with st.form("citizen_profile_update"):
                location = st.text_input("Residential area", value=detail.get("location") or "")
                address = st.text_area("Address", value=detail.get("address") or "")
                submit = st.form_submit_button("Save profile")
            if submit:
                _, update_error = request_api("PUT", "/citizens/me", payload={"location": location.strip(), "address": address.strip() or None})
                if update_error:
                    st.error(update_error)
                else:
                    st.success("Profile updated.")
    elif role == "NGO":
        organization, org_error = request_api("GET", "/organizations/me")
        st.subheader("Organization profile")
        if org_error:
            st.warning(org_error)
        elif isinstance(organization, dict):
            st.write(f"**{organization.get('name', 'Organization')}**")
            st.write(f"Address: {organization.get('address', 'Not provided')}")
            st.write(f"Verification: {organization.get('verification_status', 'PENDING')}")
            st.write(f"Registration review: {organization.get('registration_verification_status', 'PENDING')}")
            _show_ngo_eligibility(organization, None)
            st.caption("Complete accurate organization and registration details. Changes require Administrator review; changing the organization contact phone clears its current phone verification.")
            with st.form("ngo_profile_details"):
                ngo_name = st.text_input("Organization name", value=organization.get("name") or "", max_chars=150)
                registration_number = st.text_input("Registration number", value=organization.get("registration_number") or "", max_chars=100)
                registration_authority = st.text_input("Registration authority", value=organization.get("registration_authority") or "", max_chars=120)
                ngo_description = st.text_area("Organization description", value=organization.get("description") or "", max_chars=4000)
                ngo_address = st.text_area("Organization address", value=organization.get("address") or "", max_chars=2000)
                contact_email = st.text_input("Organization contact email", value=organization.get("contact_email") or "", max_chars=150)
                contact_phone = st.text_input("Organization contact phone", value=organization.get("contact_phone") or "", max_chars=20)
                save_details = st.form_submit_button("Save organization details")
            if save_details:
                if not ngo_name.strip() or not ngo_address.strip() or not contact_email.strip() or not contact_phone.strip():
                    st.error("Organization name, address, contact email and contact phone are required.")
                else:
                    detail_payload = {
                        "name": ngo_name.strip(),
                        "registration_number": registration_number.strip() or None,
                        "registration_authority": registration_authority.strip() or None,
                        "description": ngo_description.strip() or None,
                        "address": ngo_address.strip(),
                        "contact_email": contact_email.strip(),
                        "contact_phone": contact_phone.strip(),
                    }
                    _, details_error = request_api("PUT", "/organizations/me", payload=detail_payload)
                    if details_error:
                        st.error(details_error)
                    else:
                        st.success("Organization details saved and submitted for Administrator review.")
            st.caption("Changing operational areas returns the organization to administrator review before new support offers can be made.")
            current_areas = organization.get("operational_areas") or []
            with st.form("ngo_operational_areas"):
                area_text = st.text_area("Operational areas", value="\n".join(current_areas), help="Enter one district, town or service area per line.")
                save_areas = st.form_submit_button("Save operational areas")
            if save_areas:
                areas = list(dict.fromkeys(item.strip() for line in area_text.splitlines() for item in line.split(",") if item.strip()))
                if len(areas) > 50 or any(len(item) > 120 for item in areas):
                    st.error("Enter at most 50 operational areas, each no longer than 120 characters.")
                else:
                    _, update_error = request_api("PATCH", "/organizations/me/operational-areas", payload={"operational_areas": areas})
                    if update_error:
                        st.error(update_error)
                    else:
                        st.success("Operational areas saved and submitted for administrator review.")
