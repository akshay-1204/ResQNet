"""ResQNet role-isolated Streamlit application entry point."""
from __future__ import annotations

from pathlib import Path

import requests
import streamlit as st

from components.portal_access import login_failure_message, normalize_public_role, pages_for_role, portal_for_role
from components.browser_auth import account_changed, browser_auth
from components.auth_navigation import (
    apply_auth_transition,
    auth_sections,
    clear_login_credentials,
    profile_check_can_retry,
    queue_auth_transition,
    queue_password_reset_if_success,
)
from components.signup import render_organization_signup, render_signup, render_volunteer_signup
from components.safe_page_errors import run_navigation_safely
from components.top_navigation import render_top_navigation
from services.api_client import API_BASE, clear_private_session, request_api


st.set_page_config(page_title="ResQNet | Connecting Help. Saving Lives.", page_icon=str(Path(__file__).resolve().parent / "assets" / "brand" / "resqnet-mark.svg"), layout="wide", initial_sidebar_state="collapsed", menu_items={})
css = Path(__file__).resolve().parent / "styles" / "dashboard.css"
if css.exists():
    st.markdown(f"<style>{css.read_text(encoding='utf-8')}</style>", unsafe_allow_html=True)

PORTALS = {
    "Citizen": ("CITIZEN", "Find help, report emergencies, and track relief."),
    "Volunteer": ("VOLUNTEER", "Support approved field operations and assignments."),
    "NGO": ("NGO", "Coordinate verified organization resources and offers."),
    "Administrator": ("ADMIN", "Manage disaster response and authorized operations."),
}
BROWSER_PORTAL_LABELS = {
    "citizen": "Citizen",
    "volunteer": "Volunteer",
    "ngo": "NGO",
    "admin": "Administrator",
}


def _portal_for_role(role: str) -> str | None:
    return portal_for_role(role)


def _public_landing() -> None:
    st.markdown("<div class='rq-brand'>🛟 ResQ<span>Net</span><small>Connecting Help. Saving Lives.</small></div>", unsafe_allow_html=True)
    with st.container(key="landing_hero", width="stretch"):
        hero_text, hero_art = st.columns([1.65, 1], vertical_alignment="center")
        with hero_text:
            st.markdown("""<section class='rq-hero'><p class='rq-eyebrow'>DISASTER RESPONSE NETWORK</p>
              <h1>Help moves faster<br/>when we work together.</h1>
              <p>One trusted place to find relief, coordinate support, and keep people informed during emergencies.</p>
              <p class='rq-hero-note'>Emergency? Call <strong>112</strong>. Submitting a report does not guarantee dispatch.</p></section>""", unsafe_allow_html=True)
        with hero_art:
            st.image(str(Path(__file__).resolve().parent / "assets" / "brand" / "hero-rescue.svg"), width="stretch")
    st.subheader("Choose your portal")
    st.caption("Your role is confirmed by ResQNet after sign-in. Portal selection never grants permissions.")
    with st.container(key="portal_cards", width="stretch"):
        cols = st.columns(4)
        icons = {"Citizen": "citizen", "Volunteer": "volunteer", "NGO": "ngo", "Administrator": "administrator"}
        for col, (name, (_, description)) in zip(cols, PORTALS.items()):
            with col:
                with st.container(border=True):
                    st.image(str(Path(__file__).resolve().parent / "assets" / "icons" / f"{icons[name]}.svg"), width=52)
                    st.markdown(f"### {name}")
                    st.write(description)
                    if st.button(f"Continue as {name}", key=f"portal_{name}", width="stretch", type="primary" if name == "Citizen" else "secondary"):
                        st.session_state["selected_portal"] = name
                        st.rerun()
    st.markdown("<p class='rq-footnote'>ResQNet recommendations are advisory. Critical resource allocations require authorized human approval.</p>", unsafe_allow_html=True)


def _portal_auth(portal: str) -> None:
    expected_role = PORTALS[portal][0]
    if st.session_state.pop(f"_clear_login_credentials_{portal}", False):
        clear_login_credentials(st.session_state, portal)
    st.markdown(f"### {portal} portal")
    st.caption(PORTALS[portal][1])
    if st.button("← All portals", key="back_to_portals"):
        st.session_state.pop("selected_portal", None)
        st.rerun()
    setup_status = None
    if portal == "Administrator":
        try:
            status_response = requests.get(f"{API_BASE}/auth/admin/initialization-status", timeout=8)
            status_response.raise_for_status()
            payload = status_response.json()
            setup_status = payload if isinstance(payload, dict) else None
        except (requests.RequestException, ValueError):
            setup_status = None
    setup_pending = bool(st.session_state.get("admin_enrollment_token") or st.session_state.get("admin_recovery_codes_once"))
    options = auth_sections(
        portal,
        setup_available=bool(setup_status and setup_status.get("setup_available")),
        setup_pending=setup_pending,
    )
    section_key = f"auth_section_{portal}"
    if st.session_state.get(section_key) not in options:
        st.session_state[section_key] = options[0]
    section = st.radio(
        "Authentication options", options, key=section_key, horizontal=True,
        label_visibility="collapsed",
    )
    flash_key = f"auth_flash_{portal}"
    flash_message = st.session_state.pop(flash_key, None)
    if flash_message and section == "Sign in":
        st.success(flash_message)
    browser_auth_notice = st.session_state.pop("browser_auth_notice", None)
    if browser_auth_notice:
        st.info(browser_auth_notice)
    login_failure = st.session_state.pop(f"login_failure_notice_{portal}", None)
    if login_failure and section == "Sign in":
        st.error(login_failure)

    if section == "Sign in":
        auth_result = browser_auth("login", portal=portal, key=f"browser-login-{portal}")
        if isinstance(auth_result, dict) and auth_result.get("kind") == "login_failed":
            # The browser component reports only a coarse failure event. Keep
            # feedback in Streamlit session state so the message survives the
            # component-triggered rerun; never reflect server details or email.
            failure = login_failure_message(expected_role)
            st.session_state[f"login_failure_notice_{portal}"] = failure
            st.error(failure)
        if isinstance(auth_result, dict) and auth_result.get("kind") == "authenticated":
            access = auth_result.get("access_token")
            if auth_result.get("role") != expected_role or not isinstance(access, str) or not access:
                st.error("The authentication service returned an invalid session.")
            else:
                clear_private_session()
                st.session_state["access_token"] = access
                st.session_state["token"] = access
                try:
                    profile_response = requests.get(
                        f"{API_BASE}/users/me",
                        headers={"Authorization": f"Bearer {access}"},
                        timeout=10,
                    )
                    if not profile_response.ok:
                        raise ValueError("profile verification failed")
                    user = profile_response.json()
                except (requests.RequestException, ValueError):
                    st.session_state["selected_portal"] = portal
                    st.warning("Sign-in succeeded, but ResQNet could not verify the account profile. Retry in a moment.")
                    if st.button("Retry account verification", key=f"retry_profile_{portal}"):
                        st.rerun()
                else:
                    if normalize_public_role(user.get("role")) != expected_role:
                        st.session_state["browser_logout_portal"] = portal
                        st.session_state["browser_logout_epoch"] = st.session_state.get("browser_logout_epoch", 0) + 1
                        st.error("This account belongs to a different portal. Choose its matching portal to sign in.")
                        st.rerun()
                    else:
                        st.session_state["user"] = user
                        st.session_state["authenticated_user_id"] = user.get("id")
                        st.session_state["selected_portal"] = None
                        # Login already returned a fresh access token and set
                        # the HttpOnly refresh cookie. Avoid an immediate
                        # second rotation from the restore component on this
                        # rerun; a hard reload could cancel that response
                        # after rotation and leave the browser with a stale
                        # cookie.
                        st.session_state["browser_auth_skip_restore_once"] = True
                        portal_key = portal.lower()
                        if portal_key == "administrator":
                            portal_key = "admin"
                        st.session_state["browser_auth_portal"] = portal_key
                        st.session_state["browser_auth_expires_in"] = auth_result.get("expires_in", 1800)
                        st.session_state["browser_auth_restore_epoch"] = st.session_state.get("browser_auth_restore_epoch", 0) + 1
                        st.rerun()
        with st.expander("Forgot password?"):
            with st.form("password_recovery_request"):
                recovery_email = st.text_input("Account email", key=f"recovery_request_email_{portal}")
                recovery_submit = st.form_submit_button("Send recovery instructions")
            if recovery_submit:
                try:
                    r = requests.post(f"{API_BASE}/auth/password-recovery", json={"email": recovery_email.strip()}, timeout=12)
                    if r.ok:
                        st.success("If the account is eligible, recovery instructions will be sent.")
                    else:
                        st.success("If the account is eligible, recovery instructions will be sent.")
                except requests.RequestException:
                    st.warning("Password recovery is temporarily unavailable.")
            with st.form("password_recovery_confirm"):
                recovery_token = st.text_input("Recovery token", key=f"recovery_token_{portal}")
                new_password = st.text_input("New password", type="password", key=f"recovery_new_password_{portal}")
                confirm_password = st.text_input("Confirm new password", type="password", key=f"recovery_confirm_password_{portal}")
                reset_submit = st.form_submit_button("Update password")
            if reset_submit:
                if new_password != confirm_password or len(new_password) < 12:
                    st.error("Use matching passwords with at least 12 characters.")
                else:
                    try:
                        r = requests.post(f"{API_BASE}/auth/password-recovery/confirm", json={"token": recovery_token, "new_password": new_password}, timeout=12)
                        if queue_password_reset_if_success(
                            st.session_state,
                            succeeded=r.ok,
                            portal=portal,
                            email=st.session_state.get(f"recovery_request_email_{portal}", ""),
                        ):
                            st.rerun()
                        else:
                            st.error("The recovery token is invalid or expired.")
                    except requests.RequestException:
                        st.warning("Password recovery is temporarily unavailable.")
    elif section == "Sign up":
        on_success = lambda email: _registration_succeeded(portal, email)
        if portal == "Citizen":
            render_signup(API_BASE, on_success=on_success)
        elif portal == "Volunteer":
            render_volunteer_signup(API_BASE, on_success=on_success)
        else:
            render_organization_signup(API_BASE, on_success=on_success)
    elif section == "One-time setup":
        if setup_status is None:
            if setup_pending:
                _admin_initialization({"initialized": False, "setup_available": False})
            else:
                st.info("Administrator setup status is unavailable. Setup stays hidden until the backend confirms it is available.")
        else:
            _admin_initialization(setup_status)


def _registration_succeeded(portal: str, email: str) -> None:
    queue_auth_transition(st.session_state, action="registration", portal=portal, email=email)
    st.rerun()


def _admin_initialization(status_data: dict) -> None:
    pending_enrollment = bool(st.session_state.get("admin_enrollment_token"))
    recovery_codes = st.session_state.get("admin_recovery_codes_once")
    if (status_data.get("initialized") or not status_data.get("setup_available")) and not (pending_enrollment or recovery_codes):
        st.success("Administrator setup is complete.")
        st.info("Select the Administrator sign in tab above to continue.")
        return
    if not pending_enrollment and not recovery_codes:
        st.info("One-time secure setup is available. An operator-provisioned setup token is required.")
        with st.form("admin_initialize"):
            setup_token = st.text_input("Operator setup token", type="password")
            name = st.text_input("Administrator name")
            email = st.text_input("Administrator email")
            phone = st.text_input("Phone number")
            password = st.text_input("Password", type="password")
            confirmation = st.text_input("Confirm password", type="password")
            submit = st.form_submit_button("Create administrator and begin MFA enrollment", type="primary")
        if not submit:
            return
        if password != confirmation or len(password) < 12:
            st.error("Use matching passwords with at least 12 characters.")
            return
        try:
            response = requests.post(f"{API_BASE}/auth/admin/initialize", json={"setup_token": setup_token, "full_name": name.strip(), "email": email.strip(), "phone": phone.strip(), "password": password}, timeout=15)
            if not response.ok:
                st.error("Administrator setup could not be completed. Verify the token or contact the operator.")
                return
            result = response.json()
            st.session_state["admin_enrollment_token"] = result.get("enrollment_token")
            st.session_state["admin_totp_secret_once"] = result.get("totp_secret")
            st.session_state["admin_otp_uri_once"] = result.get("otpauth_uri")
            st.success("Administrator created. Add the authenticator using the secret or URI below, then confirm a current code.")
            st.rerun()
        except (requests.RequestException, ValueError):
            st.error("Administrator setup is temporarily unavailable.")
    if st.session_state.get("admin_enrollment_token"):
        st.warning("Store the secret safely now. It is shown only in this setup session.")
        st.code(st.session_state.get("admin_totp_secret_once") or "", language=None)
        st.code(st.session_state.get("admin_otp_uri_once") or "", language=None)
        with st.form("admin_mfa_confirm"):
            code = st.text_input("Current six-digit authenticator code", max_chars=6)
            confirm = st.form_submit_button("Confirm MFA enrollment")
        if confirm:
            try:
                response = requests.post(f"{API_BASE}/auth/admin/mfa/confirm", json={"enrollment_token": st.session_state["admin_enrollment_token"], "code": code}, timeout=12)
                if response.ok:
                    st.session_state["admin_recovery_codes_once"] = response.json().get("recovery_codes", [])
                    st.session_state.pop("admin_enrollment_token", None)
                    st.session_state.pop("admin_totp_secret_once", None)
                    st.session_state.pop("admin_otp_uri_once", None)
                    st.rerun()
                else:
                    st.error("The authenticator code could not be confirmed.")
            except (requests.RequestException, ValueError):
                st.error("MFA confirmation is temporarily unavailable.")
    # Recovery codes are saved after confirmation, when the enrollment token is
    # deliberately removed. Keep this block outside the enrollment-token branch
    # so the Streamlit rerun still renders the one-time codes instead of a blank tab.
    recovery_codes = st.session_state.get("admin_recovery_codes_once")
    if recovery_codes:
        if isinstance(recovery_codes, list) and all(isinstance(code, str) and code for code in recovery_codes):
            st.success("MFA enabled. Save these recovery codes; they are shown once.")
            st.code("\n".join(recovery_codes))
            if st.button("I saved the recovery codes"):
                queue_auth_transition(
                    st.session_state, action="admin_mfa_ack", portal="Administrator"
                )
                st.rerun()
        else:
            st.warning("MFA is enabled, but recovery codes are unavailable in this setup session. Select Administrator sign in to continue; contact the authorized operator if you did not save recovery codes.")


def _authenticated_app(user: dict) -> None:
    role = normalize_public_role(user.get("role"))
    portal = _portal_for_role(role)
    if portal is None:
        st.error("This account does not have access to a public portal.")
        return
    if st.session_state.get("authenticated_user_id") != user.get("id"):
        clear_private_session()
        st.rerun()
    render_top_navigation(verify_backend=False, show_logout=False)
    st.sidebar.markdown(f"### {portal} portal")
    st.markdown(f"<div class='rq-role-pill rq-role-{role.lower()}'>{portal} workspace</div>", unsafe_allow_html=True)
    st.sidebar.caption(f"{user.get('full_name', 'ResQNet user')} · {user.get('public_reference_id') or 'Reference unavailable'}")
    st.sidebar.divider()
    st.session_state["low_bandwidth"] = bool((user.get("preferences") or {}).get("low_bandwidth_mode", False))
    options = list(pages_for_role(role))
    page = st.sidebar.radio("Navigate", options, key=f"nav_{role}", label_visibility="collapsed")
    st.sidebar.divider()
    st.sidebar.caption("AI recommendations are advisory. Resource allocation requires authorized human approval.")
    if st.sidebar.button("Sign out", width="stretch", type="secondary"):
        st.session_state["browser_logout_portal"] = portal
        st.session_state["browser_logout_epoch"] = st.session_state.get("browser_logout_epoch", 0) + 1
        st.rerun()
    from components.portal_views import render_portal_view
    render_portal_view(role, page, user)


def _install_browser_session(result: dict) -> bool | None:
    portal = BROWSER_PORTAL_LABELS.get(str(result.get("portal", "")).lower())
    access = result.get("access_token")
    expected_role = PORTALS.get(portal, (None, None))[0]
    if not expected_role or result.get("role") != expected_role or not isinstance(access, str) or not access:
        return False
    try:
        response = requests.get(
            f"{API_BASE}/users/me",
            headers={"Authorization": f"Bearer {access}"},
            timeout=10,
        )
        if response.status_code == 401:
            return False
        if not response.ok:
            return None
        user = response.json()
    except requests.RequestException:
        return None
    except ValueError:
        return False
    if normalize_public_role(user.get("role")) != expected_role:
        return False
    previous_user_id = st.session_state.get("authenticated_user_id")
    restored_user_id = user.get("id")
    if account_changed(previous_user_id, restored_user_id):
        # A different account signed into this role in another tab and rotated
        # the shared role cookie. Do not carry one account's private UI state
        # into the newly restored account.
        clear_private_session()
    st.session_state["access_token"] = access
    st.session_state["token"] = access
    st.session_state["user"] = user
    st.session_state["authenticated_user_id"] = restored_user_id
    st.session_state["selected_portal"] = None
    return True


def _browser_session_bootstrap() -> None:
    """Restore before page routing, including direct Streamlit page reloads."""
    if st.session_state.pop("browser_auth_skip_restore_once", False):
        portal = st.session_state.get("browser_auth_portal")
        if portal in BROWSER_PORTAL_LABELS:
            epoch = st.session_state.get("browser_auth_restore_epoch", 0)
            browser_auth(
                "monitor",
                portal=portal,
                expires_in=st.session_state.get("browser_auth_expires_in", 1800),
                key=f"browser-session-restore-{epoch}",
            )
        return
    if st.session_state.get("browser_logout_portal") in PORTALS:
        return
    epoch = st.session_state.get("browser_auth_restore_epoch", 0)
    result = browser_auth("restore", key=f"browser-session-restore-{epoch}")
    if not isinstance(result, dict):
        return
    kind = result.get("kind")
    portal = str(result.get("portal", "")).lower()
    portal_label = BROWSER_PORTAL_LABELS.get(portal)
    if kind == "authenticated":
        current_access = st.session_state.get("access_token") or st.session_state.get("token")
        if result.get("access_token") == current_access:
            return
        installed = _install_browser_session(result)
        if installed is True or installed is None:
            return
        clear_private_session()
        if portal_label:
            st.session_state["browser_logout_portal"] = portal_label
            st.session_state["browser_auth_notice"] = "The restored session could not be verified. Sign in again."
        return
    if kind in {"expired", "unavailable"} and portal_label:
        if kind == "expired":
            clear_private_session()
        st.session_state["selected_portal"] = portal_label
        st.session_state["browser_auth_notice"] = (
            "Your sign-in expired. Sign in again to continue."
            if kind == "expired"
            else "ResQNet could not restore your session just now. Retry or sign in again."
        )


def _finish_browser_logout() -> None:
    portal = st.session_state.get("browser_logout_portal")
    if portal not in PORTALS:
        return
    epoch = st.session_state.get("browser_logout_epoch", 0)
    result = browser_auth("logout", portal=portal, key=f"browser-logout-{epoch}")
    if isinstance(result, dict) and result.get("kind") == "logged_out":
        home_page = st.session_state.get("_resqnet_home_page")
        clear_private_session()
        st.session_state["selected_portal"] = portal
        if home_page is not None:
            st.switch_page(home_page)
            st.stop()
        st.rerun()
    if isinstance(result, dict) and result.get("kind") == "logout_unavailable":
        st.error("ResQNet could not securely sign out. Retry once the connection is available.")
        if st.button("Retry sign out", key="retry_browser_sign_out"):
            st.session_state["browser_logout_epoch"] = epoch + 1
            st.rerun()
    else:
        st.info("Signing out securely…")
    st.stop()


def main() -> None:
    apply_auth_transition(st.session_state)
    st.session_state.setdefault("token", None)
    st.session_state.setdefault("access_token", None)
    st.session_state.setdefault("user", None)
    token = st.session_state.get("access_token") or st.session_state.get("token")
    if token:
        profile, error = request_api("GET", "/users/me")
        if error or not isinstance(profile, dict):
            if profile_check_can_retry(st.session_state):
                st.warning("ResQNet could not verify your session right now. Your sign-in is retained; retry in a moment.")
                if st.button("Retry session verification", type="primary"):
                    st.rerun()
            else:
                st.info("Your session ended. Sign in again to continue.")
                _public_landing()
            return
        st.session_state["user"] = profile  # role is always sourced from the backend
        _authenticated_app(profile)
        return
    selected = st.session_state.get("selected_portal")
    st.markdown("<style>header[data-testid='stHeader'],[data-testid='stToolbar'],section[data-testid='stSidebar'],button[data-testid='stSidebarCollapsedControl']{display:none!important}.block-container{padding-top:1.2rem}</style>", unsafe_allow_html=True)
    if selected in PORTALS:
        _portal_auth(selected)
    else:
        _public_landing()


_home_page = st.Page(main, title="ResQNet", default=True)
st.session_state["_resqnet_home_page"] = _home_page
_registered_pages = [_home_page]
_page_dir = Path(__file__).resolve().parent / "pages"
for _page_file in sorted(_page_dir.glob("*.py")):
    _registered_pages.append(st.Page(str(_page_file), title=_page_file.stem.split("_", 1)[-1].replace("_", " ")))
_browser_session_bootstrap()
if st.session_state.get("browser_logout_portal") in PORTALS:
    _finish_browser_logout()
run_navigation_safely(st.navigation(_registered_pages, position="hidden"))
