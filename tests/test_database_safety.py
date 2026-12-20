from types import SimpleNamespace

import pytest

import database_safety


class _URL:
    def __init__(self, database, host="127.0.0.1", port=5432, password=None):
        self.database = database
        self.host = host
        self.port = port
        self.password = password

    def set(self, database):
        return _URL(database, self.host, self.port, self.password)


def _engine(database, host="127.0.0.1", port=5432, password=None, nonce="test-nonce-which-is-longer-than-thirty-two-chars"):
    return SimpleNamespace(
        url=_URL(database, host, port, password),
        connect=lambda: _Connection(database, nonce),
    )


class _Result:
    def __init__(self, value):
        self.value = value

    def scalar_one(self):
        return self.value

    def scalar_one_or_none(self):
        return self.value


class _Connection:
    def __init__(self, database, nonce="test-nonce-which-is-longer-than-thirty-two-chars"):
        self.database = database
        self.nonce = nonce

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, statement, parameters=None):
        if "current_database" in str(statement):
            return _Result(self.database)
        return _Result(self.nonce)


def _connection(database):
    return _Connection(database)


class _FakeEngine:
    def __init__(self, url, nonce="test-nonce-which-is-longer-than-thirty-two-chars"):
        self.url = url
        self.nonce = nonce

    def connect(self):
        return _Connection(self.url.database, self.nonce)

    def dispose(self):
        pass


def test_ci_guard_accepts_only_the_loopback_ci_base_database(monkeypatch):
    monkeypatch.setenv("RESQNET_CI", "1")
    monkeypatch.setenv("RESQNET_CI_DATABASE_PORT", "5432")
    monkeypatch.setenv("RESQNET_CI_DATABASE_NONCE", "test-nonce-which-is-longer-than-thirty-two-chars")
    monkeypatch.setattr(database_safety, "create_engine", lambda url, **kwargs: _FakeEngine(url))
    database_safety.assert_application_test_database(_engine("resqnet_ci_app_db"))


def test_ci_guard_requires_both_database_identity_markers(monkeypatch):
    nonce = "test-nonce-which-is-longer-than-thirty-two-chars"
    monkeypatch.setenv("RESQNET_CI", "1")
    monkeypatch.setenv("RESQNET_CI_DATABASE_PORT", "5432")
    monkeypatch.setenv("RESQNET_CI_DATABASE_NONCE", nonce)
    monkeypatch.setattr(
        database_safety,
        "create_engine",
        lambda url, **kwargs: _FakeEngine(
            url,
            nonce="wrong-disposable-marker" if url.database == "resqnet_test_db" else nonce,
        ),
    )
    with pytest.raises(RuntimeError):
        database_safety.assert_application_test_database(_engine("resqnet_ci_app_db", nonce=nonce))


@pytest.mark.parametrize("database", ["resqnet_db", "resqnet_qa_db", "resqnet_test_db"])
def test_ci_guard_rejects_non_base_database_names(monkeypatch, database):
    monkeypatch.setenv("RESQNET_CI", "1")
    monkeypatch.setenv("RESQNET_CI_DATABASE_PORT", "5432")
    monkeypatch.setenv("RESQNET_CI_DATABASE_NONCE", "test-nonce-which-is-longer-than-thirty-two-chars")
    with pytest.raises(RuntimeError):
        database_safety.assert_application_test_database(_engine(database))


def test_ci_guard_rejects_non_loopback_hosts(monkeypatch):
    monkeypatch.setenv("RESQNET_CI", "1")
    monkeypatch.setenv("RESQNET_CI_DATABASE_PORT", "5432")
    monkeypatch.setenv("RESQNET_CI_DATABASE_NONCE", "test-nonce-which-is-longer-than-thirty-two-chars")
    with pytest.raises(RuntimeError):
        database_safety.assert_application_test_database(_engine("resqnet_ci_app_db", host="db.example"))


def test_ci_guard_rejects_non_service_ports(monkeypatch):
    monkeypatch.setenv("RESQNET_CI", "1")
    monkeypatch.setenv("RESQNET_CI_DATABASE_PORT", "5432")
    monkeypatch.setenv("RESQNET_CI_DATABASE_NONCE", "test-nonce-which-is-longer-than-thirty-two-chars")
    with pytest.raises(RuntimeError):
        database_safety.assert_application_test_database(_engine("resqnet_ci_app_db", port=5433))


def test_ci_guard_rejects_database_credentials(monkeypatch):
    monkeypatch.setenv("RESQNET_CI", "1")
    monkeypatch.setenv("RESQNET_CI_DATABASE_PORT", "5432")
    monkeypatch.setenv("RESQNET_CI_DATABASE_NONCE", "test-nonce-which-is-longer-than-thirty-two-chars")
    with pytest.raises(RuntimeError):
        database_safety.assert_application_test_database(_engine("resqnet_ci_app_db", password="not-used"))


def test_local_guard_keeps_the_existing_base_database_requirement(monkeypatch):
    monkeypatch.delenv("RESQNET_CI", raising=False)
    database_safety.assert_application_test_database(_engine("resqnet_db"))
    with pytest.raises(RuntimeError):
        database_safety.assert_application_test_database(_engine("resqnet_ci_app_db"))
