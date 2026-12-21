from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from fastapi import HTTPException
import pytest

from app.core.security import create_token, purpose_secret_digest
from app.models.models import AdminMFACredential, AuthSession, User
from app.services.auth import refresh_token_pair, refresh_token_was_rotated, revoke_refresh_session


class _Query:
    def __init__(self, row):
        self.row = row

    def filter(self, *_args):
        return self

    def with_for_update(self):
        return self

    def first(self):
        return self.row


class _DB:
    def __init__(self, rows):
        self.rows = rows
        self.commits = 0

    def query(self, model):
        return _Query(self.rows.get(model))

    def commit(self):
        self.commits += 1


def _refresh(user_id=501, session_id=91, *, amr=None, seconds=300):
    claims = {"sub": str(user_id), "id": user_id, "sid": session_id}
    if amr is not None:
        claims["amr"] = amr
    return create_token(claims, token_type="refresh", lifetime=timedelta(seconds=seconds))


def _session(token, *, user_id=501, session_id=91, expires=None):
    return AuthSession(
        id=session_id,
        user_id=user_id,
        token_digest=purpose_secret_digest("auth-session", token),
        expires_at=expires or datetime.now(timezone.utc) + timedelta(minutes=10),
    )


def test_refresh_rotates_current_session_and_preserves_admin_mfa_claim():
    token = _refresh(amr=["pwd", "mfa"])
    session = _session(token)
    user = SimpleNamespace(id=501, role="ADMIN", is_active=True)
    mfa = SimpleNamespace(confirmed_at=datetime.now(timezone.utc))
    db = _DB({AuthSession: session, User: user, AdminMFACredential: mfa})
    pair = refresh_token_pair(db, token)
    assert pair["role"] == "ADMIN"
    assert pair["refresh_token"] != token
    assert session.token_digest == purpose_secret_digest("auth-session", pair["refresh_token"])
    assert db.commits == 1


def test_refresh_rejects_admin_session_without_mfa_and_revokes_it():
    token = _refresh(amr=["pwd"])
    session = _session(token)
    user = SimpleNamespace(id=501, role="ADMIN", is_active=True)
    mfa = SimpleNamespace(confirmed_at=datetime.now(timezone.utc))
    db = _DB({AuthSession: session, User: user, AdminMFACredential: mfa})
    with pytest.raises(HTTPException) as raised:
        refresh_token_pair(db, token)
    assert raised.value.status_code == 401
    assert session.revoked_at is not None
    assert db.commits == 1


def test_refresh_rejects_expired_session_without_rotation():
    token = _refresh()
    session = _session(token, expires=datetime.now(timezone.utc) - timedelta(seconds=1))
    db = _DB({AuthSession: session})
    with pytest.raises(HTTPException) as raised:
        refresh_token_pair(db, token)
    assert raised.value.status_code == 401
    assert session.revoked_at is None
    assert db.commits == 0


def test_refresh_rejects_invalid_or_access_token_before_database_lookup():
    db = _DB({})
    access = create_token(
        {"sub": "501", "sid": 91},
        token_type="access",
        lifetime=timedelta(minutes=5),
    )
    for token in ("not-a-token", access):
        with pytest.raises(HTTPException) as raised:
            refresh_token_pair(db, token)
        assert raised.value.status_code == 401
    assert db.commits == 0


def test_explicit_logout_revokes_only_the_matching_current_refresh_session():
    token = _refresh()
    session = _session(token)
    db = _DB({AuthSession: session})
    assert revoke_refresh_session(db, token) is True
    assert session.revoked_at is not None
    assert db.commits == 1


def test_logout_revokes_session_when_cookie_is_stale_after_concurrent_rotation():
    current = _refresh()
    stale = _refresh()
    session = _session(current)
    db = _DB({AuthSession: session})
    # The token is still a signed token for the same user/session but its
    # digest no longer matches after another tab rotated the session.
    assert revoke_refresh_session(db, stale) is True
    assert session.revoked_at is not None
    assert db.commits == 1


def test_logout_rejects_invalid_refresh_token_without_changing_session():
    current = _refresh()
    session = _session(current)
    db = _DB({AuthSession: session})
    assert revoke_refresh_session(db, "not-a-token") is False
    assert session.revoked_at is None
    assert db.commits == 0


def test_rotated_refresh_token_is_classified_without_being_accepted():
    current = _refresh()
    stale = _refresh()
    session = _session(current)
    db = _DB({AuthSession: session})
    assert refresh_token_was_rotated(db, stale) is True
    assert refresh_token_was_rotated(db, "not-a-token") is False
    assert db.commits == 0
