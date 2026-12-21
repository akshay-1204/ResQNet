"""Strict browser-origin and cookie settings for Streamlit authentication."""
from __future__ import annotations

import os
from urllib.parse import urlsplit

from fastapi import HTTPException, Request, Response

PORTAL_ROLES = {
    "citizen": "CITIZEN",
    "volunteer": "VOLUNTEER",
    "ngo": "NGO",
    "admin": "ADMIN",
}
ROLE_COOKIES = {
    "citizen": "resqnet_refresh_citizen",
    "volunteer": "resqnet_refresh_volunteer",
    "ngo": "resqnet_refresh_ngo",
    "admin": "resqnet_refresh_admin",
}


def browser_auth_origins() -> tuple[str, ...]:
    """Return only explicitly configured browser origins.

    The development defaults are loopback-only. Production has no implicit
    public origin and must explicitly configure the exact HTTPS frontend.
    """
    configured = os.getenv("RESQNET_FRONTEND_ORIGINS", "").strip()
    if not configured and os.getenv("RESQNET_ENVIRONMENT", "development").lower() != "production":
        configured = "http://127.0.0.1:18501,http://localhost:18501"
    origins: list[str] = []
    for candidate in configured.split(","):
        origin = candidate.strip().rstrip("/")
        if not origin:
            continue
        try:
            parsed = urlsplit(origin)
            parsed.port  # Validate malformed port syntax even though it is not rewritten.
        except ValueError:
            continue
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or "*" in parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path
            or parsed.query
            or parsed.fragment
            or (parsed.scheme != "https" and parsed.hostname not in {"localhost", "127.0.0.1", "::1"})
        ):
            continue
        origins.append(origin)
    return tuple(dict.fromkeys(origins))


def require_browser_origin(request: Request) -> None:
    origin = request.headers.get("origin", "").rstrip("/")
    if not origin or origin not in browser_auth_origins():
        raise HTTPException(status_code=403, detail="Browser authentication origin is not allowed")


def refresh_cookie_path() -> str:
    path = os.getenv("RESQNET_BROWSER_AUTH_COOKIE_PATH", "/auth/browser").strip()
    if (
        not path.startswith("/")
        or ";" in path
        or ".." in path
        or "//" in path
        or not path.replace("/", "").replace("-", "").replace("_", "").isalnum()
    ):
        raise RuntimeError("RESQNET_BROWSER_AUTH_COOKIE_PATH must be an absolute safe path")
    return path.rstrip("/") or "/"


def set_refresh_cookie(response: Response, portal: str, token: str, max_age: int) -> None:
    response.set_cookie(
        key=ROLE_COOKIES[portal],
        value=token,
        max_age=max_age,
        path=refresh_cookie_path(),
        secure=True,
        httponly=True,
        samesite="strict",
    )


def clear_refresh_cookie(response: Response, portal: str) -> None:
    response.delete_cookie(
        key=ROLE_COOKIES[portal],
        path=refresh_cookie_path(),
        secure=True,
        httponly=True,
        samesite="strict",
    )
