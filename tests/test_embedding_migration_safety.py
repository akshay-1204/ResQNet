import importlib.util
from pathlib import Path

import pytest


MIGRATION = Path(__file__).resolve().parents[1] / "alembic" / "versions" / "e40f92c7186b_embedding_provider_spaces.py"
spec = importlib.util.spec_from_file_location("embedding_provider_migration", MIGRATION)
migration = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(migration)


class _Result:
    def __init__(self, value):
        self.value = value

    def scalar(self):
        return self.value


class _Bind:
    def __init__(self, runtime_rows=False, settings_rows=False):
        self.runtime_rows = runtime_rows
        self.settings_rows = settings_rows

    def execute(self, statement):
        text = str(statement)
        return _Result(self.settings_rows if "embedding_provider_settings" in text else self.runtime_rows)


def test_downgrade_without_runtime_data_drops_only_additive_tables(monkeypatch):
    dropped = []
    monkeypatch.setattr(migration.context, "is_offline_mode", lambda: False)
    monkeypatch.setattr(migration.op, "get_bind", lambda: _Bind())
    monkeypatch.setattr(migration.op, "drop_table", dropped.append)
    migration.downgrade()
    assert dropped == ["embedding_provider_settings", "document_chunk_embeddings", "document_embedding_sets"]


@pytest.mark.parametrize("settings,runtime", [(True, False), (False, True)])
def test_downgrade_refuses_when_it_could_discard_runtime_configuration_or_vectors(monkeypatch, settings, runtime):
    dropped = []
    monkeypatch.setattr(migration.context, "is_offline_mode", lambda: False)
    monkeypatch.setattr(migration.op, "get_bind", lambda: _Bind(runtime_rows=runtime, settings_rows=settings))
    monkeypatch.setattr(migration.op, "drop_table", dropped.append)
    with pytest.raises(RuntimeError):
        migration.downgrade()
    assert dropped == []


def test_downgrade_refuses_offline_without_mutation(monkeypatch):
    dropped = []
    monkeypatch.setattr(migration.context, "is_offline_mode", lambda: True)
    monkeypatch.setattr(migration.op, "drop_table", dropped.append)
    with pytest.raises(RuntimeError, match="live database safety check"):
        migration.downgrade()
    assert dropped == []
