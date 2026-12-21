from app.core import safe_tracing


def test_tracing_diagnostic_is_boolean_only_and_reports_missing_configuration(monkeypatch):
    monkeypatch.delenv("LANGSMITH_API_KEY", raising=False)
    monkeypatch.setenv("LANGSMITH_PROJECT", "not-resqnet")
    monkeypatch.setenv("RESQNET_LANGSMITH_TRACING", "false")
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "false")
    status = safe_tracing.diagnostic_status()
    assert status == {
        "safe_tracing_ready": False,
        "langsmith_key_configured": False,
        "project_matches_resqnet": False,
        "automatic_tracing_disabled": True,
    }
    assert all(type(value) is bool for value in status.values())


def test_explicit_safe_tracing_configuration_reports_readiness_without_returning_key(monkeypatch):
    monkeypatch.setenv("LANGSMITH_API_KEY", "synthetic-test-key-not-a-real-secret")
    monkeypatch.setenv("LANGSMITH_PROJECT", "resqnet")
    monkeypatch.setenv("RESQNET_LANGSMITH_TRACING", "true")
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "false")
    status = safe_tracing.diagnostic_status()
    assert status["safe_tracing_ready"] is True
    assert status["project_matches_resqnet"] is True
    assert "synthetic-test-key" not in repr(status)
