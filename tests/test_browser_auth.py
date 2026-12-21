from __future__ import annotations

from fastapi import HTTPException
from fastapi.testclient import TestClient
import pytest

from app.api.routes import auth as auth_routes
from app.api.routes import users as users_routes
from app.database.db import get_db
from app.main import app


ORIGIN = "http://127.0.0.1:18501"
ROLES = {
    "citizen": "CITIZEN",
    "volunteer": "VOLUNTEER",
    "ngo": "NGO",
    "admin": "ADMIN",
}


@pytest.fixture
def client(monkeypatch):
    app.dependency_overrides[get_db] = lambda: object()
    monkeypatch.setattr(auth_routes, "enforce_rate_limit", lambda *_args, **_kwargs: None)
    with TestClient(app, base_url="https://testserver") as test_client:
        yield test_client
    app.dependency_overrides.pop(get_db, None)


def _pair(role: str, suffix: str = "one") -> dict:
    return {
        "access_token": f"synthetic-access-{suffix}",
        "refresh_token": f"synthetic-refresh-{suffix}",
        "token_type": "bearer",
        "expires_in": 1800,
        "role": role,
    }


@pytest.mark.parametrize(("portal", "role", "cookie"), [
    ("citizen", "CITIZEN", "resqnet_refresh_citizen"),
    ("volunteer", "VOLUNTEER", "resqnet_refresh_volunteer"),
    ("ngo", "NGO", "resqnet_refresh_ngo"),
    ("admin", "ADMIN", "resqnet_refresh_admin"),
])
def test_browser_login_sets_role_cookie_and_returns_no_refresh_token(
    client, monkeypatch, portal, role, cookie,
):
    called = {}

    def login(payload, _request, _db):
        called["mfa_code"] = payload.mfa_code
        return _pair(role)

    monkeypatch.setattr(users_routes, "login_user", login)
    body = {"email": "synthetic@example.com", "password": "synthetic-only-password"}
    if portal == "admin":
        body["mfa_code"] = "123456"
    response = client.post(
        f"/auth/browser/{portal}/login",
        json=body,
        headers={"Origin": ORIGIN},
    )
    assert response.status_code == 200
    assert response.json() == {
        "access_token": "synthetic-access-one",
        "token_type": "bearer",
        "expires_in": 1800,
        "role": role,
    }
    assert "refresh_token" not in response.json()
    set_cookie = response.headers["set-cookie"].lower()
    assert cookie in set_cookie
    assert "httponly" in set_cookie
    assert "secure" in set_cookie
    assert "samesite=strict" in set_cookie
    assert "path=/auth/browser" in set_cookie
    if portal == "admin":
        assert called["mfa_code"] == "123456"


@pytest.mark.parametrize(("portal", "role", "cookie"), [
    ("citizen", "CITIZEN", "resqnet_refresh_citizen"),
    ("volunteer", "VOLUNTEER", "resqnet_refresh_volunteer"),
    ("ngo", "NGO", "resqnet_refresh_ngo"),
    ("admin", "ADMIN", "resqnet_refresh_admin"),
])
def test_browser_refresh_rotates_cookie_and_never_returns_refresh_token(client, monkeypatch, portal, role, cookie):
    called = []
    client.cookies.set(cookie, "synthetic-refresh-old")

    def refresh(_db, token):
        called.append(token)
        return _pair(role, "rotated")

    monkeypatch.setattr(auth_routes, "refresh_token_pair", refresh)
    response = client.post(
        f"/auth/browser/{portal}/refresh",
        headers={"Origin": ORIGIN},
    )
    assert response.status_code == 200
    assert response.json()["access_token"] == "synthetic-access-rotated"
    assert "refresh_token" not in response.json()
    assert called == ["synthetic-refresh-old"]
    assert "synthetic-refresh-rotated" in response.headers["set-cookie"]


@pytest.mark.parametrize("portal", ["citizen", "volunteer", "ngo", "admin"])
def test_browser_refresh_rejects_expired_or_invalid_cookie_and_clears_it(client, monkeypatch, portal):
    from app.core.browser_auth import ROLE_COOKIES

    cookie = ROLE_COOKIES[portal]
    client.cookies.set(cookie, "synthetic-invalid-refresh")
    monkeypatch.setattr(
        auth_routes,
        "refresh_token_pair",
        lambda *_args: (_ for _ in ()).throw(HTTPException(status_code=401, detail="private detail")),
    )
    response = client.post(
        f"/auth/browser/{portal}/refresh",
        headers={"Origin": ORIGIN},
    )
    assert response.status_code == 401
    assert "private detail" not in response.text
    assert "max-age=0" in response.headers["set-cookie"].lower()
    assert "httponly" in response.headers["set-cookie"].lower()
    assert "secure" in response.headers["set-cookie"].lower()


def test_browser_refresh_does_not_clear_cookie_after_another_tab_rotated_it(client, monkeypatch):
    client.cookies.set("resqnet_refresh_citizen", "synthetic-stale-refresh")
    monkeypatch.setattr(
        auth_routes,
        "refresh_token_pair",
        lambda *_args: (_ for _ in ()).throw(HTTPException(status_code=401, detail="invalid")),
    )
    monkeypatch.setattr(auth_routes, "refresh_token_was_rotated", lambda *_args: True)
    response = client.post("/auth/browser/citizen/refresh", headers={"Origin": ORIGIN})
    assert response.status_code == 409
    assert "set-cookie" not in response.headers


@pytest.mark.parametrize(("portal", "cookie"), [
    ("citizen", "resqnet_refresh_citizen"),
    ("volunteer", "resqnet_refresh_volunteer"),
    ("ngo", "resqnet_refresh_ngo"),
    ("admin", "resqnet_refresh_admin"),
])
def test_browser_logout_revokes_session_and_clears_cookie(client, monkeypatch, portal, cookie):
    revoked = []
    client.cookies.set(cookie, "synthetic-refresh-role")
    monkeypatch.setattr(auth_routes, "revoke_refresh_session", lambda _db, token: revoked.append(token) or True)
    response = client.post(
        f"/auth/browser/{portal}/logout",
        headers={"Origin": ORIGIN},
    )
    assert response.status_code == 204
    assert revoked == ["synthetic-refresh-role"]
    header = response.headers["set-cookie"].lower()
    assert cookie in header
    assert "max-age=0" in header
    assert "httponly" in header and "secure" in header


@pytest.mark.parametrize("path,body", [
    ("/auth/browser/citizen/login", {"email": "x@example.com", "password": "test-only-password"}),
    ("/auth/browser/citizen/refresh", None),
    ("/auth/browser/citizen/logout", None),
])
@pytest.mark.parametrize("origin", [None, "https://attacker.example"])
def test_browser_auth_rejects_missing_or_untrusted_origin(client, monkeypatch, path, body, origin):
    called = []
    monkeypatch.setattr(users_routes, "login_user", lambda *_args: called.append("login"))
    monkeypatch.setattr(auth_routes, "refresh_token_pair", lambda *_args: called.append("refresh"))
    monkeypatch.setattr(auth_routes, "revoke_refresh_session", lambda *_args: called.append("logout"))
    headers = {"Origin": origin} if origin else {}
    response = client.post(path, json=body, headers=headers)
    assert response.status_code == 403
    assert called == []


def test_browser_login_rejects_role_switch_and_revokes_new_session(client, monkeypatch):
    monkeypatch.setattr(users_routes, "login_user", lambda *_args: _pair("VOLUNTEER"))
    revoked = []
    monkeypatch.setattr(auth_routes, "revoke_refresh_session", lambda _db, token: revoked.append(token) or True)
    response = client.post(
        "/auth/browser/citizen/login",
        json={"email": "synthetic@example.com", "password": "synthetic-only-password"},
        headers={"Origin": ORIGIN},
    )
    assert response.status_code == 403
    assert revoked == ["synthetic-refresh-one"]
    assert "synthetic-access-one" not in response.text


def test_different_role_tabs_keep_separate_refresh_cookies(client, monkeypatch):
    monkeypatch.setattr(users_routes, "login_user", lambda payload, *_args: _pair(ROLES[payload.email.split("@")[0]]))
    for portal, role in ROLES.items():
        response = client.post(
            f"/auth/browser/{portal}/login",
            json={"email": f"{portal}@example.com", "password": "synthetic-only-password"},
            headers={"Origin": ORIGIN},
        )
        assert response.status_code == 200
        assert response.json()["role"] == role
    assert client.cookies.get("resqnet_refresh_citizen") == "synthetic-refresh-one"
    assert client.cookies.get("resqnet_refresh_volunteer") == "synthetic-refresh-one"
    assert client.cookies.get("resqnet_refresh_ngo") == "synthetic-refresh-one"
    assert client.cookies.get("resqnet_refresh_admin") == "synthetic-refresh-one"


def test_browser_refresh_does_not_consume_another_role_cookie(client, monkeypatch):
    client.cookies.set("resqnet_refresh_volunteer", "synthetic-volunteer-refresh")
    called = []
    monkeypatch.setattr(auth_routes, "refresh_token_pair", lambda *_args: called.append(True))
    response = client.post("/auth/browser/citizen/refresh", headers={"Origin": ORIGIN})
    assert response.status_code == 401
    assert called == []


def test_credentialed_cors_allows_only_the_configured_frontend_origin(client):
    allowed = client.options(
        "/auth/browser/citizen/refresh",
        headers={
            "Origin": ORIGIN,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )
    assert allowed.status_code == 200
    assert allowed.headers.get("access-control-allow-origin") == ORIGIN
    assert allowed.headers.get("access-control-allow-credentials") == "true"

    denied = client.options(
        "/auth/browser/citizen/refresh",
        headers={
            "Origin": "https://attacker.example",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )
    assert denied.status_code == 400
    assert denied.headers.get("access-control-allow-origin") is None
