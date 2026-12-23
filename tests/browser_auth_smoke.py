"""Guarded disposable-database fixtures and real-browser auth smoke checks.

This script is only invoked by browser-auth.yml. Its fixed accounts and MFA
secret are synthetic CI-only values; no production identity or credential is
read, copied, or used.
"""
from __future__ import annotations

import argparse
import asyncio
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

DATABASE_NAME = "resqnet_browser_ci_db"
ORIGIN = "http://localhost:18080"
COOKIE_PATH = "/api/auth/browser"
PASSWORD = "CI-Browser-Synthetic-Only-2026!"
ADMIN_TOTP_SECRET = "JBSWY3DPEHPK3PXP"
PORTALS = {
    "citizen": ("CITIZEN", "Citizen"),
    "volunteer": ("VOLUNTEER", "Volunteer"),
    "ngo": ("ORGANIZATION", "NGO"),
    "admin": ("ADMIN", "Administrator"),
}
ACCOUNTS = {
    "citizen": ("resqnet-browser-citizen-one@example.com", "Synthetic Citizen One", "9000000101"),
    "citizen_alt": ("resqnet-browser-citizen-two@example.com", "Synthetic Citizen Two", "9000000102"),
    "volunteer": ("resqnet-browser-volunteer@example.com", "Synthetic Volunteer", "9000000103"),
    "ngo": ("resqnet-browser-ngo@example.com", "Synthetic NGO", "9000000104"),
    "admin": ("resqnet-browser-admin@example.com", "Synthetic Administrator", "9000000105"),
}


def _attested_engine():
    url = make_url(os.environ["DATABASE_URL"])
    expected_port = int(os.environ["RESQNET_CI_DATABASE_PORT"])
    nonce = os.environ.get("RESQNET_CI_DATABASE_NONCE", "")
    if (
        url.host != "127.0.0.1"
        or url.port != expected_port
        or url.database != DATABASE_NAME
        or url.password is not None
        or len(nonce) < 32
        or make_url(os.environ["RESQNET_MIGRATION_DATABASE_URL"]) != url
    ):
        raise SystemExit("Browser smoke database target guard failed")
    engine = create_engine(url, hide_parameters=True)
    with engine.connect() as connection:
        actual = connection.execute(text("SELECT current_database()")).scalar_one()
        marker = connection.execute(
            text("SELECT nonce FROM public.resqnet_ci_identity_guard WHERE database_name=:name"),
            {"name": DATABASE_NAME},
        ).scalar_one_or_none()
        if actual != DATABASE_NAME or marker != nonce:
            engine.dispose()
            raise SystemExit("Browser smoke database identity attestation failed")
    return engine


def seed_accounts() -> None:
    engine = _attested_engine()
    from app.core.security import encrypt_totp_secret, hash_password
    from app.models.models import AdminMFACredential, User

    with engine.connect() as connection:
        if connection.execute(text("SELECT to_regclass('public.users')")).scalar_one_or_none() is None:
            raise SystemExit("Browser smoke schema is not migrated")
        revision = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
        if revision != "e40f92c7186b":
            raise SystemExit("Browser smoke schema revision is unexpected")
    from sqlalchemy.orm import Session

    with Session(engine) as session:
        emails = [values[0] for values in ACCOUNTS.values()]
        existing = session.query(User.id).filter(User.email.in_(emails)).first()
        if existing is not None:
            raise SystemExit("Browser smoke synthetic accounts unexpectedly already exist")
        for key, (role, _) in PORTALS.items():
            email, name, phone = ACCOUNTS[key]
            user = User(
                full_name=name,
                email=email,
                phone=phone,
                hashed_password=hash_password(PASSWORD),
                role=role,
                is_active=True,
            )
            session.add(user)
            session.flush()
            if role == "ADMIN":
                session.add(AdminMFACredential(
                    user_id=user.id,
                    secret_ciphertext=encrypt_totp_secret(ADMIN_TOTP_SECRET),
                    confirmed_at=datetime.now(timezone.utc),
                    recovery_code_digests=[],
                ))
        email, name, phone = ACCOUNTS["citizen_alt"]
        session.add(User(
            full_name=name,
            email=email,
            phone=phone,
            hashed_password=hash_password(PASSWORD),
            role="CITIZEN",
            is_active=True,
        ))
        session.commit()
    engine.dispose()
    print("BROWSER_SMOKE_FIXTURES=PASS; synthetic roles=4; synthetic citizens=2; administrator MFA enrolled")


def _mfa_code() -> str:
    from app.core.security import totp_code

    return totp_code(ADMIN_TOTP_SECRET)


async def _wait_for_login_frame(page):
    deadline = time.monotonic() + 25
    while time.monotonic() < deadline:
        for frame in page.frames:
            try:
                if await frame.locator('input[name="email"]').count():
                    return frame
            except Exception:
                continue
        await asyncio.sleep(0.2)
    raise AssertionError("Expected sign-in form did not render")


async def _login(page, portal: str, account_key: str, *, check_invalid_then_success: bool = False):
    _, label = PORTALS[portal]
    email, _, _ = ACCOUNTS[account_key]
    await page.goto(ORIGIN, wait_until="domcontentloaded")
    await page.get_by_role("button", name=f"Continue as {label}").click()
    frame = await _wait_for_login_frame(page)
    await frame.locator('input[name="email"]').fill(email)
    if check_invalid_then_success:
        await frame.locator('input[name="password"]').fill("synthetic-invalid-password")
        if portal == "admin":
            await frame.locator('input[name="mfa_code"]').fill(_mfa_code())
        async with page.expect_response(
            lambda response: f"/auth/browser/{portal}/login" in response.url
        ) as rejected_info:
            await frame.locator('button[type="submit"]').click()
        if (await rejected_info.value).status not in {401, 403}:
            raise AssertionError("Synthetic invalid login was not rejected")
        await page.get_by_role("alert").filter(has_text="incorrect").wait_for(timeout=15000)
        if await page.locator(".rq-role-pill").count():
            raise AssertionError("Invalid credentials reached an authenticated dashboard")
        print(f"BROWSER_LOGIN_FAILURE_FEEDBACK_{portal.upper()}=PASS")
        frame = await _wait_for_login_frame(page)
        await frame.locator('input[name="email"]').fill(email)
    await frame.locator('input[name="password"]').fill(PASSWORD)
    if portal == "admin":
        await frame.locator('input[name="mfa_code"]').fill(_mfa_code())
    async with page.expect_response(
        lambda response: f"/auth/browser/{portal}/login" in response.url
    ) as login_response_info:
        await frame.locator('button[type="submit"]').click()
    login_response = await login_response_info.value
    if login_response.status != 200:
        raise AssertionError("Synthetic browser login did not succeed")
    payload = await login_response.json()
    access_token = payload.get("access_token")
    if not isinstance(access_token, str) or payload.get("role") != PORTALS[portal][0].replace("ORGANIZATION", "NGO"):
        raise AssertionError("Browser login returned an unexpected role or session")
    await page.locator(".rq-role-pill").filter(has_text=f"{label} workspace").wait_for(timeout=30000)
    body = await page.locator("body").inner_text()
    if label not in body:
        raise AssertionError("Authenticated role workspace did not render")
    print(f"BROWSER_LOGIN_{portal.upper()}=PASS")
    return access_token


async def _assert_session_cookie(context, portal: str):
    name = f"resqnet_refresh_{portal}"
    cookies = await context.cookies()
    cookie = next((item for item in cookies if item["name"] == name), None)
    if cookie is None or not cookie.get("httpOnly") or not cookie.get("secure"):
        raise AssertionError("Role-specific secure HttpOnly refresh cookie was not stored")
    if cookie.get("sameSite") != "Strict" or cookie.get("path") != COOKIE_PATH:
        raise AssertionError("Refresh cookie scope or SameSite policy is incorrect")
    return cookie["value"]


async def _sign_out(page):
    button = page.get_by_role("button", name="Sign out")
    if not await button.is_visible():
        opener = page.locator('button[data-testid="stSidebarCollapsedControl"]')
        if await opener.count():
            await opener.click()
    await page.evaluate("""() => {
      const button = [...document.querySelectorAll('button')]
        .find(item => item.innerText.trim() === 'Sign out');
      for (let node = button; node; node = node.parentElement) {
        if (node.scrollHeight > node.clientHeight) node.scrollTop = node.scrollHeight;
      }
    }""")
    # Streamlit may keep the sidebar button outside the pointer viewport even
    # after scrolling. Focusing and activating it by keyboard is both
    # accessible and exercises the same real browser control without a DOM
    # click that would bypass hit-testing.
    await button.focus(timeout=15000)
    if not await button.evaluate("element => element === document.activeElement"):
        raise AssertionError("Sign out control could not receive keyboard focus")
    await page.keyboard.press("Enter")


async def _open_sidebar(page):
    sidebar = page.locator('section[data-testid="stSidebar"]')
    if not await sidebar.is_visible():
        opener = page.locator('button[data-testid="stSidebarCollapsedControl"]')
        if await opener.count():
            await opener.click()
    await sidebar.wait_for(state="visible", timeout=10000)


async def _hard_refresh(page, portal: str) -> None:
    statuses = []

    def remember_response(response):
        if f"/auth/browser/{portal}/refresh" in response.url:
            statuses.append(response.status)

    page.on("response", remember_response)
    try:
        hint = await page.evaluate("() => sessionStorage.getItem('resqnet_portal_hint')")
        if hint != portal:
            raise AssertionError("The non-secret per-tab portal hint was not retained for refresh")
        await page.reload(wait_until="domcontentloaded")
        role_pill = page.locator(".rq-role-pill").filter(has_text=f"{PORTALS[portal][1]} workspace")
        try:
            await role_pill.wait_for(timeout=60000)
        except Exception:
            if 401 in statuses:
                category = "refresh_rejected"
            elif 409 in statuses:
                category = "concurrent_refresh_conflict"
            elif not statuses:
                category = "refresh_not_observed"
            else:
                category = "role_workspace_not_rendered"
            raise AssertionError(
                f"Browser refresh restoration failed; category={category}; response_statuses={statuses}"
            ) from None
        if not statuses or statuses[-1] != 200:
            raise AssertionError("Browser workspace rendered without a successful session refresh")
    finally:
        page.remove_listener("response", remember_response)


async def _assert_idle_access_token_refresh(page, portal: str) -> None:
    async with page.expect_response(
        lambda response: f"/auth/browser/{portal}/refresh" in response.url,
        timeout=105000,
    ) as refresh_info:
        # CI configures a two-minute access-token lifetime. Leave the page
        # idle beyond that lifetime and require the mounted monitor to renew
        # before a subsequent dashboard interaction.
        await page.wait_for_timeout(125000)
    response = await refresh_info.value
    if response.status != 200:
        raise AssertionError("Idle browser session did not renew its access token")
    sidebar = page.locator('section[data-testid="stSidebar"]')
    overview = sidebar.get_by_text("Overview", exact=True)
    if not await overview.is_visible():
        opener = page.locator('button[data-testid="stSidebarCollapsedControl"]')
        if await opener.count():
            await opener.click(timeout=15000)
        await overview.wait_for(state="visible", timeout=15000)
    await overview.evaluate("element => (element.closest('label') || element).click()")
    await page.locator(".rq-role-pill").filter(
        has_text=f"{PORTALS[portal][1]} workspace"
    ).wait_for(timeout=30000)
    print(f"BROWSER_IDLE_ACCESS_EXPIRY_INTERACTION_{portal.upper()}=PASS")


async def _assert_refresh_rejected(browser, portal: str, token: str, *, expired: bool = False):
    context = await browser.new_context()
    page = await context.new_page()
    await page.goto(ORIGIN, wait_until="domcontentloaded")
    await context.add_cookies([{
        "name": f"resqnet_refresh_{portal}",
        "value": token,
        "url": f"{ORIGIN}{COOKIE_PATH}/",
        "secure": True,
        "httpOnly": True,
        "sameSite": "Strict",
    }])
    status = await page.evaluate(
        """async (path) => (await fetch(path, {method: 'POST', credentials: 'include', cache: 'no-store'})).status""",
        f"/api/auth/browser/{portal}/refresh",
    )
    if status != 401:
        raise AssertionError("Invalid or expired browser refresh cookie was not rejected")
    remaining = await context.cookies()
    if any(item["name"] == f"resqnet_refresh_{portal}" for item in remaining):
        raise AssertionError("Rejected browser refresh cookie was not cleared")
    await context.close()
    print(f"BROWSER_{portal.upper()}_{'EXPIRED' if expired else 'INVALID'}_COOKIE=PASS")


async def run_browser_checks() -> None:
    from jose import jwt
    from playwright.async_api import async_playwright

    from app.core.security import ALGORITHM, JWT_ISSUER, SECRET_KEY

    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch()
        context = await browser.new_context()
        pages = {}

        # A valid password for another role must not establish this portal.
        wrong_role = await context.new_page()
        await wrong_role.goto(ORIGIN, wait_until="domcontentloaded")
        await wrong_role.get_by_role("button", name="Continue as Citizen").click()
        frame = await _wait_for_login_frame(wrong_role)
        await frame.locator('input[name="email"]').fill(ACCOUNTS["volunteer"][0])
        await frame.locator('input[name="password"]').fill(PASSWORD)
        await frame.locator('button[type="submit"]').click()
        await frame.get_by_role("status").filter(has_text="not accepted").wait_for(timeout=15000)
        await wrong_role.get_by_role("alert").filter(has_text="incorrect").wait_for(timeout=15000)
        if await wrong_role.locator(".rq-role-pill").count():
            raise AssertionError("A mismatched role reached a portal dashboard")
        if any(item["name"] == "resqnet_refresh_citizen" for item in await context.cookies()):
            raise AssertionError("Mismatched portal login created a role cookie")
        await wrong_role.close()
        print("BROWSER_ROLE_MISMATCH_DENIED=PASS")

        for portal in PORTALS:
            page = await context.new_page()
            account = portal
            if portal == "admin":
                # Confirm that Administrator credentials alone are insufficient.
                await page.goto(ORIGIN, wait_until="domcontentloaded")
                await page.get_by_role("button", name="Continue as Administrator").click()
                frame = await _wait_for_login_frame(page)
                await frame.locator('input[name="email"]').fill(ACCOUNTS["admin"][0])
                await frame.locator('input[name="password"]').fill(PASSWORD)
                invalid_code = "000000" if _mfa_code() != "000000" else "000001"
                await frame.locator('input[name="mfa_code"]').fill(invalid_code)
                await frame.locator('button[type="submit"]').click()
                await frame.get_by_role("status").filter(has_text="not accepted").wait_for(timeout=15000)
                if any(item["name"] == "resqnet_refresh_admin" for item in await context.cookies()):
                    raise AssertionError("Rejected Administrator MFA attempt created a session cookie")
            access_token = await _login(page, portal, account, check_invalid_then_success=True)
            if portal != "admin":
                denied = await context.request.get(
                    "http://127.0.0.1:8000/users/",
                    headers={"Authorization": f"Bearer {access_token}"},
                )
                if denied.status != 403:
                    raise AssertionError("A non-administrator accessed the administrator account route")
                print(f"BROWSER_RBAC_{portal.upper()}_ADMIN_ROUTE_DENIED=PASS")
            else:
                allowed = await context.request.get(
                    "http://127.0.0.1:8000/users/",
                    headers={"Authorization": f"Bearer {access_token}"},
                )
                if allowed.status != 200:
                    raise AssertionError("The Administrator browser session could not access its authorized route")
                print("BROWSER_RBAC_ADMIN_ROUTE_ALLOWED=PASS")
            cookie_value = await _assert_session_cookie(context, portal)
            storage = await page.evaluate("""() => ({local: JSON.stringify(localStorage), session: JSON.stringify(sessionStorage)})""")
            if re.search(r"access_token|refresh_token|CI-Browser-Synthetic-Only", storage["local"] + storage["session"], re.I):
                raise AssertionError("Browser storage contains an authentication credential")

            if portal in {"citizen", "admin"}:
                await _assert_idle_access_token_refresh(page, portal)
            await _hard_refresh(page, portal)
            await _assert_session_cookie(context, portal)
            print(f"BROWSER_HARD_REFRESH_{portal.upper()}=PASS")
            pages[portal] = (page, cookie_value, access_token)

        citizen_page = pages["citizen"][0]
        citizen_alt = await context.new_page()
        await _login(citizen_alt, "citizen", "citizen_alt")
        switched_cookie_value = await _assert_session_cookie(context, "citizen")
        # The next sign-out must test the currently active account's session;
        # the replaced account's old session is intentionally not reused.
        pages["citizen"] = (citizen_page, switched_cookie_value, pages["citizen"][2])
        # The role cookie is shared by tabs; refresh must replace the first
        # tab's old account state with the independently verified new account.
        await citizen_page.reload(wait_until="domcontentloaded")
        await _open_sidebar(citizen_page)
        sidebar_text = await citizen_page.locator('section[data-testid="stSidebar"]').inner_text()
        if ACCOUNTS["citizen_alt"][1] not in sidebar_text:
            raise AssertionError("Refreshed Citizen tab did not restore the other synthetic account")
        print("BROWSER_ACCOUNT_SWITCH_ISOLATION=PASS")

        await asyncio.gather(
            citizen_page.reload(wait_until="domcontentloaded"),
            citizen_alt.reload(wait_until="domcontentloaded"),
        )
        await citizen_page.locator(".rq-role-pill").filter(has_text="Citizen workspace").wait_for(timeout=30000)
        await citizen_alt.locator(".rq-role-pill").filter(has_text="Citizen workspace").wait_for(timeout=30000)
        print("BROWSER_CONCURRENT_TAB_REFRESH=PASS")

        # Distinct role sessions remain independent in a shared browser.
        cookie_names = {item["name"] for item in await context.cookies()}
        expected_cookies = {f"resqnet_refresh_{portal}" for portal in PORTALS}
        if not expected_cookies.issubset(cookie_names):
            raise AssertionError("Concurrent role sessions did not keep separate cookies")
        for portal, (page, old_token, _access_token) in pages.items():
            await _sign_out(page)
            await _wait_for_login_frame(page)
            if any(item["name"] == f"resqnet_refresh_{portal}" for item in await context.cookies()):
                raise AssertionError("Sign out did not clear the role refresh cookie")
            await _assert_refresh_rejected(browser, portal, old_token)
            print(f"BROWSER_LOGOUT_{portal.upper()}=PASS")

        # A signed expired token is distinguishable from a malformed cookie at
        # the browser boundary and must be rejected with the cookie cleared.
        now = datetime.now(timezone.utc)
        expired_token = jwt.encode({
            "iss": JWT_ISSUER,
            "sub": "1",
            "id": 1,
            "sid": 1,
            "amr": ["pwd"],
            "token_type": "refresh",
            "iat": int((now - timedelta(minutes=5)).timestamp()),
            "nbf": int((now - timedelta(minutes=5)).timestamp()),
            "exp": int((now - timedelta(minutes=2)).timestamp()),
            "jti": "synthetic-browser-expired",
        }, SECRET_KEY, algorithm=ALGORITHM)
        await _assert_refresh_rejected(browser, "citizen", "not-a-valid-synthetic-jwt")
        await _assert_refresh_rejected(browser, "citizen", expired_token, expired=True)

        # Login changes the dashboard only after the backend validates the
        # selected role; a Citizen receives no administrator navigation.
        role_text = await citizen_alt.locator("body").inner_text()
        if "Human approvals" in role_text or "Administrator portal" in role_text:
            raise AssertionError("Citizen UI exposed Administrator navigation")
        print("BROWSER_ROLE_DASHBOARD_ISOLATION=PASS")
        await context.close()
        await browser.close()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", action="store_true")
    parser.add_argument("--browser", action="store_true")
    args = parser.parse_args()
    if args.seed == args.browser:
        raise SystemExit("Select exactly one browser smoke action")
    if args.seed:
        seed_accounts()
    else:
        asyncio.run(run_browser_checks())


if __name__ == "__main__":
    main()
