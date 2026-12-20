from types import SimpleNamespace

import pytest

from app.ai.workflows import setup_checkpoints as checkpoint_setup


def test_checkpoint_setup_refuses_unexpected_configured_database(monkeypatch):
    monkeypatch.setattr(checkpoint_setup, "engine", SimpleNamespace(url=SimpleNamespace(database="primary")))
    with pytest.raises(ValueError, match="configured database"):
        checkpoint_setup.setup_checkpoints("resqnet_test_db")


def test_checkpoint_setup_checks_actual_database_before_writing(monkeypatch):
    class FakeUrl:
        database = "resqnet_test_db"

        def set(self, **kwargs):
            return self

        def render_as_string(self, **kwargs):
            return "fake-connection"

    class FakeConnection:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def execute(self, query):
            assert query == "SELECT current_database()"
            return SimpleNamespace(fetchone=lambda: {"current_database": "unexpected"})

    monkeypatch.setattr(checkpoint_setup, "engine", SimpleNamespace(url=FakeUrl()))
    monkeypatch.setattr(checkpoint_setup, "connect", lambda *args, **kwargs: FakeConnection())
    monkeypatch.setattr(checkpoint_setup, "PostgresSaver", lambda *args: pytest.fail("Setup must not run"))
    # The setup helper intentionally maps raw connection failures into a
    # sanitized exception after identity verification fails.
    with pytest.raises(RuntimeError, match="Checkpoint setup failed"):
        checkpoint_setup.setup_checkpoints("resqnet_test_db")


def test_checkpoint_setup_runs_after_database_verification(monkeypatch):
    events = []

    class FakeUrl:
        database = "resqnet_test_db"

        def set(self, **kwargs):
            return self

        def render_as_string(self, **kwargs):
            return "fake-connection"

    class FakeConnection:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def execute(self, query):
            events.append(query)
            return SimpleNamespace(fetchone=lambda: {"current_database": "resqnet_test_db"})

    monkeypatch.setattr(checkpoint_setup, "engine", SimpleNamespace(url=FakeUrl()))
    monkeypatch.setattr(checkpoint_setup, "connect", lambda *args, **kwargs: FakeConnection())
    monkeypatch.setattr(checkpoint_setup, "PostgresSaver", lambda connection: SimpleNamespace(setup=lambda: events.append("setup")))
    checkpoint_setup.setup_checkpoints("resqnet_test_db")
    assert events == ["SELECT current_database()", "setup"]
