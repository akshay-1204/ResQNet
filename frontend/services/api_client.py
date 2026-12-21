"""Centralized, session-aware HTTP client for the Streamlit frontend."""
from __future__ import annotations

import logging
import os
from io import TextIOBase
from pathlib import Path
from typing import Any

import requests
import streamlit as st
from dotenv.parser import parse_stream

# Read and retain only the public API base URL from the root .env. Parsing the
# file into dotenv_values() would also materialize backend secrets in this
# Streamlit process, even if the dictionary were only used for one public key.
ROOT_ENV = Path(__file__).resolve().parents[2] / ".env"


def _public_api_url_from_stream(stream: TextIOBase) -> str | None:
    value = None
    for binding in parse_stream(stream):
        if binding.key == "RESQNET_API_URL":
            value = binding.value
    return value


def _read_public_api_url(path: Path) -> str | None:
    try:
        with path.open("r", encoding="utf-8-sig") as stream:
            return _public_api_url_from_stream(stream)
    except OSError:
        return None


ROOT_API_URL = _read_public_api_url(ROOT_ENV) if ROOT_ENV.is_file() else None

# Match Uvicorn's standard default; explicit environment configuration or
# command-line port changes must point both local services at the same backend.
API_BASE = (os.getenv("RESQNET_API_URL") or ROOT_API_URL or "http://127.0.0.1:8000").rstrip("/")
logger = logging.getLogger(__name__)
SAFE_ERRORS = {
    400: "The request could not be completed. Check the submitted information.",
    401: "Your session has expired. Please sign in again.",
    403: "You do not have permission to perform this action.",
    404: "The requested record was not found or is not available to this account.",
    409: "The record changed or a review requirement is incomplete. Refresh and check the status and required steps.",
    422: "Some submitted fields need correction.",
    429: "Too many requests. Please wait before trying again.",
}

# Allowlisted domain explanations. Never render arbitrary backend details: they
# may contain user supplied text or private operational context.
SAFE_DOMAIN_ERRORS = {
    "ADMIN_REAUTH_REQUIRED": "The password or authenticator verification failed. Try again with your current password and a fresh authenticator code.",
    "ADMIN_RECOVERY_REPLACEMENT_IN_PROGRESS": "A recovery-code replacement is already in progress. Wait a moment and try again.",
    "ADMIN_RECOVERY_REPLACEMENT_CONFIRMATION_REQUIRED": "Confirm that you want to invalidate existing recovery codes before replacing them.",
    "ADMIN_SECURITY_CONFIGURATION_UNAVAILABLE": "Administrator security settings are temporarily unavailable. Contact the authorized operator.",
    "Verified mobile and a non-MOCK identity review are required before volunteer approval": "Volunteer approval is pending. Confirm the volunteer has verified their mobile number and completed genuine identity review; synthetic MOCK checks do not qualify.",
    "Representative identity, contact and registration review are required before NGO approval": "Organization approval is pending. Complete representative identity, contact, and registration review first.",
    "An authorized representative must verify the contact mobile before NGO approval": "Organization approval is pending. The authorized representative must verify the registered contact mobile first.",
    "A genuine non-MOCK representative identity review is required before NGO approval": "Organization approval is pending. Complete the representative’s genuine identity review; synthetic MOCK checks do not qualify.",
    "That volunteer status transition is not allowed": "This volunteer status can’t move to that decision. Refresh the review and choose an available next step.",
    "That organization status transition is not allowed": "This organization status can’t move to that decision. Refresh the review and choose an available next step.",
    "That verification status transition is not allowed": "This identity review can’t move to that decision. Refresh the review and choose an available next step.",
    "CATEGORY_NOT_SUPPORTED": (
        "This disaster is not configured to accept that assistance category. "
        "Choose another supported category or submit Emergency SOS for review."
    ),
    "DISASTER_INACTIVE": (
        "This disaster is not accepting new relief requests. Submit Emergency SOS for review."
    ),
    "DISASTER_CLOSED": (
        "This disaster is closed to new relief requests. Submit Emergency SOS for review."
    ),
    "MANUAL_REVIEW_REQUIRED": (
        "The incident could not be matched automatically to both the configured geographic boundary and administrative area. Check every configured area field, including a PIN code when one is specified. If the confirmed location and area conflict, use Emergency SOS for authorized review."
    ),
    "LOCATION_UNCONFIRMED": (
        "Confirm the incident location or submit Emergency SOS for review."
    ),
    "LOCATION_UNCERTAIN": (
        "The incident location is uncertain and needs review. Submit Emergency SOS for review."
    ),
    "OUTSIDE_AFFECTED_AREA": (
        "This location is outside the configured affected area. Submit Emergency SOS for review."
    ),
}

SAFE_VOLUNTEER_ELIGIBILITY = {
    "VOLUNTEER_PROFILE_MISSING": "Create your Volunteer profile before declaring availability.",
    "ACCOUNT_NOT_ACTIVE": "Your account is inactive. Contact an Administrator for assistance.",
    "GENUINE_PHONE_VERIFICATION_REQUIRED": "Genuine phone verification is required. MOCK or unknown verification does not qualify.",
    "ADMINISTRATOR_PROFILE_APPROVAL_REQUIRED": "Your Volunteer profile is awaiting Administrator approval.",
    "IDENTITY_REVIEW_REQUIRED": "Complete the required identity review before becoming operationally available.",
    "PROFILE_NOT_READY": "Your profile is not marked operationally ready. An Administrator must complete the required review.",
    "GENUINE_IDENTITY_REVIEW_REQUIRED": "A genuine, non-MOCK identity review is required. MOCK verification does not qualify.",
    "OVERALL_AVAILABILITY_REQUIRED": "Set your overall Volunteer availability to Available under Skills and qualifications before declaring disaster-specific availability.",
}
SAFE_ORGANIZATION_ELIGIBILITY = {
    "ORGANIZATION_PROFILE_MISSING": "No organization profile is linked to this account. Contact an Administrator.",
    "ORGANIZATION_ADMIN_APPROVAL_REQUIRED": "The organization profile is awaiting Administrator approval.",
    "ORGANIZATION_IDENTITY_REVIEW_REQUIRED": "The representative identity review must be completed before operations.",
    "ORGANIZATION_REGISTRATION_REVIEW_REQUIRED": "The organization registration evidence must be reviewed and verified by an Administrator.",
    "ORGANIZATION_REPRESENTATIVE_INACTIVE": "The representative account is inactive. Contact an Administrator.",
    "ORGANIZATION_REPRESENTATIVE_PHONE_REQUIRED": "The representative must complete genuine phone-control verification. MOCK or unknown provenance does not qualify.",
    "ORGANIZATION_CONTACT_PHONE_REQUIRED": "The organization contact phone must be verified separately unless it is the same number as the representative phone.",
    "ORGANIZATION_GENUINE_REPRESENTATIVE_IDENTITY_REQUIRED": "A current genuine, non-MOCK representative identity review is required.",
}


def clear_private_session() -> None:
    """Clear every account-scoped value before logout, expiry, or account switch."""
    for key in list(st.session_state.keys()):
        if key not in {"selected_portal"}:
            del st.session_state[key]
    st.session_state["access_token"] = None
    st.session_state["refresh_token"] = None
    st.session_state["token"] = None  # compatibility for existing page components
    st.session_state["user"] = None


def api_error(response: requests.Response) -> str:
    # Only known domain codes are mapped. Arbitrary backend details can include
    # user supplied text or private request data and must never be reflected.
    try:
        detail = response.json().get("detail")
        if isinstance(detail, dict):
            safe_message = SAFE_DOMAIN_ERRORS.get(str(detail.get("code", "")))
            if safe_message:
                return safe_message
            if detail.get("code") == "VOLUNTEER_OPERATIONAL_ELIGIBILITY_INCOMPLETE":
                missing = detail.get("missing")
                if isinstance(missing, list):
                    messages = [SAFE_VOLUNTEER_ELIGIBILITY[item] for item in missing
                                if isinstance(item, str) and item in SAFE_VOLUNTEER_ELIGIBILITY]
                    if messages:
                        return "Availability is not available yet: " + " ".join(messages)
            if detail.get("code") == "ORGANIZATION_OPERATIONAL_ELIGIBILITY_INCOMPLETE":
                missing = detail.get("missing")
                if isinstance(missing, list):
                    messages = [SAFE_ORGANIZATION_ELIGIBILITY[item] for item in missing
                                if isinstance(item, str) and item in SAFE_ORGANIZATION_ELIGIBILITY]
                    if messages:
                        return "Organization operations are not available yet: " + " ".join(messages)
        elif isinstance(detail, str):
            safe_message = SAFE_DOMAIN_ERRORS.get(detail)
            if safe_message:
                return safe_message
    except (ValueError, AttributeError, TypeError):
        pass
    return SAFE_ERRORS.get(response.status_code, f"Request failed (HTTP {response.status_code}).")


def _is_current_session_reauthentication_error(response: requests.Response) -> bool:
    """Distinguish failed step-up checks from an expired bearer session.

    A valid access token may receive 401 when a sensitive operation requires a
    fresh password/TOTP check. That must not clear the user's existing session.
    """
    try:
        detail = response.json().get("detail")
        return isinstance(detail, dict) and detail.get("code") == "ADMIN_REAUTH_REQUIRED"
    except (ValueError, AttributeError, TypeError):
        return False


def _transport_error_category(exc: requests.RequestException) -> str:
    """Return an allowlisted transport category without retaining exception text."""
    if isinstance(exc, requests.Timeout):
        return "TIMEOUT"
    if isinstance(exc, requests.ConnectionError):
        return "CONNECTION"
    return "REQUEST_FAILURE"


def _refresh() -> bool:
    refresh_token = st.session_state.get("refresh_token")
    if not refresh_token:
        return False
    try:
        response = requests.post(
            f"{API_BASE}/auth/token/refresh", json={"refresh_token": refresh_token}, timeout=10
        )
        if not response.ok:
            return False
        pair = response.json()
        access = pair.get("access_token")
        rotated = pair.get("refresh_token")
        if not access or not rotated:
            return False
        st.session_state["access_token"] = access
        st.session_state["refresh_token"] = rotated
        st.session_state["token"] = access
        return True
    except (requests.RequestException, ValueError):
        return False


def request_api(
    method: str,
    path: str,
    *,
    payload: dict[str, Any] | None = None,
    form_data: dict[str, Any] | None = None,
    files: dict[str, Any] | None = None,
    extra_headers: dict[str, str] | None = None,
    timeout: int = 15,
) -> tuple[Any | None, str | None]:
    """Authenticated request; only safe reads are repeated after token rotation."""
    token = st.session_state.get("access_token") or st.session_state.get("token")
    if not token:
        return None, "Please sign in first."
    method = method.upper()
    headers = {"Authorization": f"Bearer {token}"}
    if extra_headers:
        headers.update({key: value for key, value in extra_headers.items() if key.lower() != "authorization"})
    try:
        response = requests.request(
            method, f"{API_BASE}{path}", headers=headers,
            json=payload, data=form_data, files=files, timeout=timeout,
        )
        if response.status_code == 401 and method in {"GET", "HEAD"} and _refresh():
            token = st.session_state.get("access_token")
            headers["Authorization"] = f"Bearer {token}"
            response = requests.request(
                method, f"{API_BASE}{path}", headers=headers,
                json=payload, data=form_data, files=files, timeout=timeout,
            )
    except requests.RequestException as exc:
        # The request path and exception text can include private context.
        # Log only the HTTP method and a bounded exception category.
        logger.warning("frontend_api_transport_failure method=%s category=%s",
                       method, _transport_error_category(exc))
        return None, "ResQNet is temporarily unavailable. Check your connection and try again."
    if response.status_code == 401:
        if not _is_current_session_reauthentication_error(response):
            clear_private_session()
            return None, SAFE_ERRORS[401]
        return None, api_error(response)
    if not response.ok:
        return None, api_error(response)
    if response.status_code == 204 or not response.content:
        return {}, None
    try:
        return response.json(), None
    except ValueError:
        return None, "The service returned an invalid response."


def get_collection(path: str) -> tuple[list[dict[str, Any]] | None, str | None]:
    result, error = request_api("GET", path)
    if error:
        return None, error
    if isinstance(result, list):
        return result, None
    if isinstance(result, dict) and isinstance(result.get("items"), list):
        return result["items"], None
    return None, "Unexpected response format."
