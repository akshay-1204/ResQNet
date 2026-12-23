from pathlib import Path
import re
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"
if str(FRONTEND) not in sys.path:
    sys.path.insert(0, str(FRONTEND))
import components.browser_auth as browser_auth_module
from components.browser_auth import account_changed
from app.core.browser_auth import browser_auth_origins, refresh_cookie_path
WIDGET = ROOT / "frontend" / "components" / "browser_auth_widget" / "index.html"
FRONTEND_APP = ROOT / "frontend" / "app.py"
API_CLIENT = ROOT / "frontend" / "services" / "api_client.py"


def test_browser_component_uses_only_a_nonsecret_per_tab_role_hint():
    source = WIDGET.read_text(encoding="utf-8")
    assert not re.search(r"\blocalStorage\.(?:setItem|getItem)", source)
    assert 'sessionStorage.setItem("resqnet_portal_hint", portal)' in source
    assert not re.search(
        r"sessionStorage\.(?:setItem|getItem)\([^\n]*(?:access_token|refresh_token|password|mfa)",
        source,
        re.IGNORECASE,
    )
    assert "credentials: \"include\"" in source
    assert "navigator.locks" in source
    assert "cache: \"no-store\", keepalive: true" in source


def test_browser_refresh_retries_rotation_races_and_logout_serializes_across_tabs():
    source = WIDGET.read_text(encoding="utf-8")
    assert 'navigator.locks.request("resqnet-auth-refresh-" + portal, sendLogout)' in source
    assert "if (response.status === 409) return" in source
    assert "const retryDelays = [150, 300, 600]" in source
    assert "attempt <= retryDelays.length" in source


def test_login_component_sets_a_usable_role_specific_frame_height():
    source = WIDGET.read_text(encoding="utf-8")
    assert f'setFrameHeight(portal === "admin" ? 260 : 190)' in source


def test_streamlit_keeps_access_tokens_server_side_and_no_refresh_token():
    app_source = FRONTEND_APP.read_text(encoding="utf-8")
    client_source = API_CLIENT.read_text(encoding="utf-8")
    assert 'st.session_state["refresh_token"]' not in app_source
    assert 'st.session_state["refresh_token"]' not in client_source
    assert 'st.session_state["access_token"] = access' in app_source


def test_browser_login_failure_is_reported_to_streamlit_and_persisted_safely():
    app_source = FRONTEND_APP.read_text(encoding="utf-8")
    component_source = WIDGET.read_text(encoding="utf-8")
    assert 'send({kind: "login_failed", portal})' in component_source
    assert 'auth_result.get("kind") == "login_failed"' in app_source
    assert 'st.session_state[f"login_failure_notice_{portal}"] = failure' in app_source
    assert 'login_failure = st.session_state.pop(f"login_failure_notice_{portal}", None)' in app_source
    assert "login_failure_message(expected_role)" in app_source
    assert "This account belongs to a different portal" not in component_source


@pytest.mark.parametrize("role", ["CITIZEN", "VOLUNTEER", "NGO", "ADMIN"])
def test_login_failure_message_is_sanitized_and_does_not_enumerate_accounts(role):
    from components.portal_access import login_failure_message

    message = login_failure_message(role)
    assert "incorrect" in message.lower()
    assert "different portal" not in message.lower()
    assert "email" in message.lower()


def test_successful_login_skips_only_the_redundant_restore_on_its_next_rerun():
    app_source = FRONTEND_APP.read_text(encoding="utf-8")
    assert 'st.session_state["browser_auth_skip_restore_once"] = True' in app_source
    assert 'st.session_state.pop("browser_auth_skip_restore_once", False)' in app_source
    assert 'if portal_key == "administrator":' in app_source
    assert 'portal_key = "admin"' in app_source
    assert 'browser_auth(\n                "monitor",' in app_source
    assert 'if (mode === "monitor" && allowedPortals.has(portal))' in WIDGET.read_text(encoding="utf-8")
    assert 'startRefreshMonitor(base, portal, args.expires_in)' in WIDGET.read_text(encoding="utf-8")
    assert 'expires_in: result.expires_in' in WIDGET.read_text(encoding="utf-8")


def test_browser_component_protocol_is_versioned_and_sends_to_its_parent_origin():
    source = WIDGET.read_text(encoding="utf-8")
    assert 'type: "streamlit:componentReady", apiVersion: 1' in source
    assert 'window.location.origin' in source
    assert 'type: "streamlit:setComponentValue"' in source


def test_administrator_portal_uses_the_admin_cookie_route(monkeypatch):
    monkeypatch.setattr(browser_auth_module, "_browser_auth_component", lambda **kwargs: kwargs)
    result = browser_auth_module.browser_auth("login", portal="Administrator", key="synthetic-key")
    assert result["portal"] == "admin"


@pytest.mark.parametrize(
    ("previous", "restored", "changed"),
    [(101, 101, False), (101, 202, True), (None, 202, False), (101, None, False)],
)
def test_account_change_detection_clears_only_verified_different_accounts(previous, restored, changed):
    assert account_changed(previous, restored) is changed


def test_browser_auth_configuration_fails_closed_for_production_and_wildcard_origins(monkeypatch):
    monkeypatch.setenv("RESQNET_ENVIRONMENT", "production")
    monkeypatch.delenv("RESQNET_FRONTEND_ORIGINS", raising=False)
    assert browser_auth_origins() == ()
    monkeypatch.setenv("RESQNET_FRONTEND_ORIGINS", "https://*.example.test,https://trusted.example.test")
    assert browser_auth_origins() == ("https://trusted.example.test",)


def test_cookie_path_rejects_unsafe_configuration(monkeypatch):
    monkeypatch.setenv("RESQNET_BROWSER_AUTH_COOKIE_PATH", "/api//auth/browser")
    with pytest.raises(RuntimeError):
        refresh_cookie_path()
