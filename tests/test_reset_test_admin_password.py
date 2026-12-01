from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.core import reset_test_admin_password as reset


def make_db(database, user):
    db = MagicMock()
    db.execute.return_value.scalar_one.return_value = database
    db.query.return_value.filter.return_value.with_for_update.return_value.first.return_value = user
    return db


def test_reset_only_updates_selected_admin_and_checks_login(monkeypatch):
    admin = SimpleNamespace(id=12, email="admin@example.com", role="ADMIN", is_active=True, hashed_password="old")
    db = make_db("resqnet_test_db", admin)
    monkeypatch.setattr(reset, "hash_password", lambda password: "new-hash")
    login = MagicMock()
    monkeypatch.setattr(reset, "login_user", login)
    assert reset.reset_password(db, 12, "synthetic-password") == (12, "admin@example.com")
    assert (admin.id, admin.email, admin.role, admin.is_active, admin.hashed_password) == (12, "admin@example.com", "ADMIN", True, "new-hash")
    login.assert_called_once()
    db.flush.assert_called_once()


def test_wrong_database_rejected_before_user_lookup():
    db = make_db("resqnet_db", None)
    with pytest.raises(ValueError, match="database"):
        reset.reset_password(db, 12, "synthetic-password")
    db.query.assert_not_called()


@pytest.mark.parametrize("user", [None, SimpleNamespace(role="CITIZEN", is_active=True), SimpleNamespace(role="ADMIN", is_active=False)])
def test_missing_or_ineligible_account_rejected(user):
    db = make_db("resqnet_test_db", user)
    with pytest.raises(ValueError, match="active administrator"):
        reset.reset_password(db, 12, "synthetic-password")
    db.flush.assert_not_called()
