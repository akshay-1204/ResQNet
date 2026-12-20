"""Small, testable Streamlit authentication navigation state transitions."""
from __future__ import annotations

from collections.abc import MutableMapping
from typing import Any


PENDING_TRANSITION = "_pending_auth_navigation"
PORTALS = {"Citizen", "Volunteer", "NGO", "Administrator"}


def auth_sections(portal: str, *, setup_available: bool = False, setup_pending: bool = False) -> list[str]:
    if portal not in PORTALS:
        return []
    options = ["Sign in", "Sign up"] if portal != "Administrator" else ["Sign in"]
    if portal == "Administrator" and (setup_available or setup_pending):
        options.append("One-time setup")
    return options


def queue_auth_transition(
    state: MutableMapping[str, Any], *, action: str, portal: str, email: str | None = None
) -> None:
    """Defer widget-key changes until the next Streamlit run, before rendering widgets."""
    if action not in {"registration", "password_reset", "admin_mfa_ack"} or portal not in PORTALS:
        raise ValueError("Unsupported authentication navigation transition")
    state[PENDING_TRANSITION] = {"action": action, "portal": portal, "email": email}


def clear_login_credentials(state: MutableMapping[str, Any], portal: str) -> None:
    """Clear password and authenticator inputs after a failed sign-in."""
    if portal not in PORTALS:
        return
    state[f"login_password_{portal}"] = ""
    if portal == "Administrator":
        state["login_mfa_Administrator"] = ""


def profile_check_can_retry(state: MutableMapping[str, Any]) -> bool:
    """Keep a possibly valid session after a transient profile-check failure."""
    return bool(state.get("access_token") or state.get("token"))


def queue_password_reset_if_success(
    state: MutableMapping[str, Any], *, succeeded: bool, portal: str, email: str | None = None
) -> bool:
    """Queue navigation only after the backend confirms a password reset."""
    if not succeeded:
        return False
    queue_auth_transition(state, action="password_reset", portal=portal, email=email)
    return True


def apply_auth_transition(state: MutableMapping[str, Any]) -> bool:
    """Apply a queued transition before widgets are instantiated on the rerun."""
    pending = state.pop(PENDING_TRANSITION, None)
    if not isinstance(pending, dict):
        return False
    action, portal = pending.get("action"), pending.get("portal")
    if action not in {"registration", "password_reset", "admin_mfa_ack"} or portal not in PORTALS:
        return False

    state["selected_portal"] = portal
    state[f"auth_section_{portal}"] = "Sign in"
    state[f"login_password_{portal}"] = ""

    if action == "registration":
        state[f"auth_flash_{portal}"] = "Account created successfully. Please sign in."
        email = pending.get("email")
        if isinstance(email, str):
            state[f"login_email_{portal}"] = email.strip()
        for key in (
            "signup_password", "signup_confirm",
            "volunteer_signup_password", "volunteer_signup_confirm",
            "ngo_signup_password", "ngo_signup_confirm",
        ):
            state.pop(key, None)
    elif action == "password_reset":
        state[f"auth_flash_{portal}"] = "Password updated successfully. Please sign in with your new password."
        email = pending.get("email")
        if isinstance(email, str) and email.strip():
            state[f"login_email_{portal}"] = email.strip()
        for key in (
            f"recovery_token_{portal}", f"recovery_new_password_{portal}",
            f"recovery_confirm_password_{portal}",
        ):
            state.pop(key, None)
    else:
        state.pop("admin_enrollment_token", None)
        state.pop("admin_totp_secret_once", None)
        state.pop("admin_otp_uri_once", None)
        state.pop("admin_recovery_codes_once", None)
        state["login_mfa_Administrator"] = ""
        state["auth_flash_Administrator"] = "Administrator MFA setup is complete. Please sign in."
    return True


def return_to_portal_sign_in(state: MutableMapping[str, Any], portal: str) -> None:
    """Route a logged-out user to only their own portal's sign-in view."""
    if portal not in PORTALS:
        raise ValueError("Unsupported public portal")
    state["selected_portal"] = portal
    state[f"auth_section_{portal}"] = "Sign in"
