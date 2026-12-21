from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.services import chatbot_service as chatbot
from app.core.nvidia_client import configured_output_tokens
from app.ai.workflows.chatbot_workflow import build_chat_graph


@pytest.mark.parametrize("role", ["CITIZEN", "VOLUNTEER", "NGO", "ADMIN"])
def test_capability_questions_use_explicit_deterministic_route(role):
    for question in ("Hi, how can you help me?", "Hello"):
        result = chatbot.classify_chat_query(question, role)
        assert result.route == "CAPABILITY"
        assert result.reason == "deterministic_capability_introduction"


@pytest.mark.parametrize("role", ["CITIZEN", "VOLUNTEER", "NGO", "ADMIN"])
def test_emergency_instructions_are_policy_questions_not_emergency_dispatch(role):
    result = chatbot.classify_chat_query("Where can I find emergency instructions?", role)
    assert result.route == "RAG"
    assert result.requested_tools == []


def test_immediate_danger_still_uses_deterministic_emergency_route():
    result = chatbot.classify_chat_query("I am in immediate danger", "CITIZEN")
    assert result.route == "EMERGENCY"


@pytest.mark.parametrize(
    ("route_name", "node_result", "expected_source", "expected_error"),
    [
        ("CAPABILITY", {"answer": "Role capability response.", "answer_source": "DETERMINISTIC_CAPABILITY"},
         "DETERMINISTIC_CAPABILITY", None),
        ("GENERAL", {"answer": "Safe fallback.", "response_status": "FALLBACK", "safe_error": "PROVIDER_TIMEOUT"},
         None, "PROVIDER_TIMEOUT"),
    ],
)
def test_compiled_chat_graph_retains_diagnostic_state_fields(
    route_name, node_result, expected_source, expected_error,
):
    route = chatbot.ChatRouteResult(route=route_name, language="en", reason="synthetic_test")
    graph = build_chat_graph(
        classify=lambda _state: {"route_result": route},
        gather=lambda _state: {"evidence": {}},
        answer=lambda _state: node_result,
        static_answer=lambda _state: node_result,
    )
    result = graph.invoke({"query": "synthetic", "role": "CITIZEN"})
    assert result.get("answer_source") == expected_source
    assert result.get("safe_error") == expected_error


@pytest.mark.parametrize("role", ["CITIZEN", "VOLUNTEER", "NGO", "ADMIN"])
def test_capability_introduction_is_read_only_and_role_named(role):
    response = chatbot._static_response("CAPABILITY", "en", role=role)
    assert "ResQNet" in response
    assert "read-only" in response
    assert "cannot approve" in response


def test_configured_output_budget_is_bounded_and_recovers_invalid_configuration(monkeypatch):
    monkeypatch.setenv("RESQNET_CHAT_MAX_OUTPUT_TOKENS", "64")
    assert configured_output_tokens("RESQNET_CHAT_MAX_OUTPUT_TOKENS", 1024) == 128
    monkeypatch.setenv("RESQNET_CHAT_MAX_OUTPUT_TOKENS", "999999")
    assert configured_output_tokens("RESQNET_CHAT_MAX_OUTPUT_TOKENS", 1024) == 2048
    monkeypatch.setenv("RESQNET_CHAT_MAX_OUTPUT_TOKENS", "bad")
    assert configured_output_tokens("RESQNET_CHAT_MAX_OUTPUT_TOKENS", 1024) == 1024


def test_truncated_chat_response_retries_once_with_a_bounded_budget(monkeypatch):
    budgets = []
    results = [
        SimpleNamespace(content="", response_metadata={"finish_reason": "length"}),
        SimpleNamespace(content="A complete synthetic answer.", response_metadata={"finish_reason": "stop"}),
    ]

    class Model:
        def bind(self, **kwargs):
            budgets.append(kwargs["max_tokens"])
            return self

    monkeypatch.setenv("RESQNET_CHAT_MAX_OUTPUT_TOKENS", "512")
    monkeypatch.setattr(chatbot, "get_nvidia_chat_model", lambda: Model())
    monkeypatch.setattr(chatbot, "invoke_llm_safely", lambda _model, invoke: invoke())
    monkeypatch.setattr(chatbot, "invoke_chat_model", lambda _model, _messages: results.pop(0))

    answer, error = chatbot._generate_chat_answer([{"role": "user", "content": "synthetic"}])
    assert answer == "A complete synthetic answer."
    assert error is None
    assert budgets == [512, 1536]
    assert results == []


def test_retry_does_not_bypass_policy_citation_validation(monkeypatch):
    responses = [
        SimpleNamespace(content="", response_metadata={"finish_reason": "length"}),
        SimpleNamespace(content="This policy allows the action without a source label.",
                         response_metadata={"finish_reason": "stop"}),
    ]
    budgets = []

    class Model:
        def bind(self, **kwargs):
            budgets.append(kwargs["max_tokens"])
            return self

    citation = {
        "reference": "P1", "document_title": "Synthetic policy",
        "source_classification": "OFFICIAL", "excerpt": "Synthetic test excerpt",
    }
    monkeypatch.setenv("RESQNET_CHAT_MAX_OUTPUT_TOKENS", "512")
    monkeypatch.setattr(chatbot, "get_nvidia_chat_model", lambda: Model())
    monkeypatch.setattr(chatbot, "invoke_llm_safely", lambda _model, invoke: invoke())
    monkeypatch.setattr(chatbot, "invoke_chat_model", lambda _model, _messages: responses.pop(0))

    result = chatbot._answer_with_provider(
        db=None,
        user=SimpleNamespace(role="CITIZEN"),
        state={
            "route_result": chatbot.ChatRouteResult(route="RAG", language="en", reason="policy_question"),
            "query": "Synthetic policy question",
            "history": [],
            "evidence": {"policy_citations": [citation], "operational_facts": [],
                         "operational_sources": [], "limitations": []},
        },
    )
    assert budgets == [512, 1536]
    assert result["response_status"] == "FALLBACK"
    assert result["safe_error"] == "MODEL_OUTPUT_CITATION_REQUIRED"
    assert "valid" in result["answer"].lower()


def test_non_length_empty_chat_response_is_classified_without_retry(monkeypatch):
    calls = []

    class Model:
        def bind(self, **_kwargs):
            return self

    monkeypatch.setattr(chatbot, "get_nvidia_chat_model", lambda: Model())
    monkeypatch.setattr(chatbot, "invoke_llm_safely", lambda _model, invoke: invoke())
    monkeypatch.setattr(
        chatbot, "invoke_chat_model",
        lambda _model, _messages: calls.append(True) or SimpleNamespace(content="", response_metadata={"finish_reason": "stop"}),
    )
    answer, error = chatbot._generate_chat_answer([{"role": "user", "content": "synthetic"}])
    assert answer is None
    assert error == "MODEL_OUTPUT_EMPTY"
    assert len(calls) == 1


@pytest.mark.parametrize(
    ("status", "expected"),
    [(401, "PROVIDER_AUTHENTICATION_FAILED"), (429, "PROVIDER_RATE_LIMITED"),
     (503, "PROVIDER_UNAVAILABLE"), (400, "PROVIDER_REQUEST_REJECTED")],
)
def test_provider_errors_are_safely_classified(status, expected):
    error = RuntimeError("synthetic private body must not be included")
    error.response = SimpleNamespace(status_code=status)
    assert chatbot._safe_provider_error(error) == expected
    assert "private body" not in chatbot._safe_provider_error(error)


def test_general_provider_fallback_records_a_safe_reason(monkeypatch):
    monkeypatch.setattr(chatbot, "_generate_chat_answer", lambda _messages: (None, "PROVIDER_TIMEOUT"))
    output = chatbot._answer_with_provider(
        db=None,
        user=SimpleNamespace(role="CITIZEN"),
        state={"route_result": chatbot.ChatRouteResult(route="GENERAL", language="en", reason="general_assistance"),
               "query": "synthetic greeting", "history": []},
    )
    assert output["response_status"] == "FALLBACK"
    assert output["safe_error"] == "PROVIDER_TIMEOUT"
