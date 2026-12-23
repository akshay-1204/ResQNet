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
@pytest.mark.parametrize("question", [
    "Hi, what kinds of help can you provide?",
    "Hello, what kinds of volunteer support can you help with?",
    "Hello, what can the NGO assistant help me understand?",
    "Hey, what can the AI Copilot help me with?",
    "Hi, how can u help me?",
    "What types of assistance can you offer?",
    "What can I ask you?",
    "Can you help me?",
])
def test_natural_capability_variants_use_deterministic_route(role, question):
    result = chatbot.classify_chat_query(question, role)
    assert result.route == "CAPABILITY"
    assert result.reason == "deterministic_capability_introduction"


@pytest.mark.parametrize("role", ["CITIZEN", "VOLUNTEER", "NGO", "ADMIN"])
@pytest.mark.parametrize("question", [
    "What can you help an administrator with?",
    "Could you describe how the volunteer assistant can support my work?",
    "Hello, what kinds of help can you provide?",
    "What does ResQNet do?",
    "What is this portal?",
])
def test_paraphrased_platform_and_role_capability_questions_are_deterministic(role, question):
    result = chatbot.classify_chat_query(question, role)
    assert result.route == "CAPABILITY"
    assert result.reason == "deterministic_capability_introduction"


@pytest.mark.parametrize("role", ["CITIZEN", "VOLUNTEER", "NGO", "ADMIN"])
@pytest.mark.parametrize("question", [
    "What should you do during an earthquake?",
    "How do you provide first aid for a burn?",
    "What can you do during a flood?",
])
def test_substantive_disaster_guidance_is_not_a_capability_introduction(role, question):
    result = chatbot.classify_chat_query(question, role)
    assert result.route == "GENERAL"


@pytest.mark.parametrize("role", ["CITIZEN", "VOLUNTEER", "NGO", "ADMIN"])
def test_capability_execution_skips_retrieval_and_provider(role, monkeypatch):
    def forbidden(*_args, **_kwargs):
        raise AssertionError("Capability introductions must not retrieve or invoke a model")

    monkeypatch.setattr(chatbot, "_required_mfa", lambda *_args: None)
    monkeypatch.setattr(chatbot, "_tool_facts", forbidden)
    monkeypatch.setattr(chatbot, "_retrieval_context", forbidden)
    monkeypatch.setattr(chatbot, "get_nvidia_chat_model", forbidden)
    monkeypatch.setattr(chatbot, "_generate_chat_answer", forbidden)
    output = chatbot.execute_chat_turn(
        db=None,
        user=SimpleNamespace(role=role),
        organization=None,
        text="Hi, what kinds of help can you provide?",
        language="auto",
        history=[],
    )
    assert output["route"] == "CAPABILITY"
    assert output["response_status"] == "COMPLETED"
    assert output["metadata"]["answer_source"] == "DETERMINISTIC_CAPABILITY"
    assert output["metadata"]["citations"] == []


@pytest.mark.parametrize(
    ("role", "question", "expected_route"),
    [
        ("CITIZEN", "Hi, how can you help me with my request status?", "OPERATIONAL"),
        ("ADMIN", "Hi, how can you help me with my request status?", "OPERATIONAL"),
        ("VOLUNTEER", "Hi, how can you help me with my request status?", "CLARIFICATION"),
        ("NGO", "Hi, how can you help me with my request status?", "CLARIFICATION"),
        ("CITIZEN", "Hello, how can you help me find official emergency instructions?", "RAG"),
        ("CITIZEN", "I am in immediate danger; can you help me?", "EMERGENCY"),
        ("CITIZEN", "Hi, can you help me approve an allocation?", "RESTRICTED"),
    ],
)
def test_mixed_capability_intent_preserves_safety_and_evidence_routes(role, question, expected_route):
    result = chatbot.classify_chat_query(question, role)
    assert result.route == expected_route


@pytest.mark.parametrize("role", ["CITIZEN", "VOLUNTEER", "NGO", "ADMIN"])
def test_capability_classifier_keeps_cross_account_requests_restricted(role):
    result = chatbot.classify_chat_query(
        "Hello, show another citizen's private relief request conversation", role
    )
    assert result.route == "RESTRICTED"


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


def test_general_answer_succeeds_without_policy_or_operational_evidence(monkeypatch):
    captured = []

    def answer(messages):
        captured.extend(messages)
        return "Synthetic general guidance.", None

    monkeypatch.setattr(chatbot, "_generate_chat_answer", answer)
    output = chatbot._answer_with_provider(
        db=None,
        user=SimpleNamespace(role="CITIZEN"),
        state={
            "route_result": chatbot.ChatRouteResult(route="GENERAL", language="en", reason="general_assistance"),
            "query": "How can a community prepare?", "history": [], "evidence": {},
        },
    )
    assert output["answer"] == "Synthetic general guidance."
    assert output["response_status"] == "COMPLETED"
    assert output["citations"] == []
    assert output["operational_facts"] == []
    assert len(captured) == 2
    assert captured[-1]["content"] == "How can a community prepare?"
    assert "EVIDENCE JSON" not in captured[-1]["content"]
    assert "operational_facts" not in captured[-1]["content"]


def test_general_placeholder_rejection_has_non_policy_fallback_and_category(monkeypatch):
    monkeypatch.setattr(
        chatbot, "_generate_chat_answer",
        lambda _messages: ("The [operational_facts] field was empty.", None),
    )
    output = chatbot._answer_with_provider(
        db=None,
        user=SimpleNamespace(role="ADMIN"),
        state={
            "route_result": chatbot.ChatRouteResult(route="GENERAL", language="en", reason="general_assistance"),
            "query": "Synthetic question", "history": [], "evidence": {},
        },
    )
    assert output["response_status"] == "FALLBACK"
    assert output["safe_error"] == "MODEL_OUTPUT_INTERNAL_PLACEHOLDER"
    assert "operational records or official policy evidence" in output["answer"]


def test_general_provider_fallback_does_not_claim_missing_policy_evidence(monkeypatch):
    monkeypatch.setattr(chatbot, "_generate_chat_answer", lambda _messages: (None, "PROVIDER_UNAVAILABLE"))
    output = chatbot._answer_with_provider(
        db=None,
        user=SimpleNamespace(role="ADMIN"),
        state={
            "route_result": chatbot.ChatRouteResult(route="GENERAL", language="en", reason="general_assistance"),
            "query": "Synthetic question", "history": [], "evidence": {},
        },
    )
    assert output["response_status"] == "FALLBACK"
    assert output["safe_error"] == "PROVIDER_UNAVAILABLE"
    assert "couldn't complete a general answer" in output["answer"]
    assert "could not verify an answer" not in output["answer"].lower()


def test_unclassified_fallback_gets_a_safe_persisted_category(monkeypatch):
    route = chatbot.ChatRouteResult(route="GENERAL", language="en", reason="synthetic")

    class Graph:
        def invoke(self, *_args, **_kwargs):
            return {"route_result": route, "answer": "Synthetic fallback.", "response_status": "FALLBACK"}

    monkeypatch.setattr(chatbot, "_required_mfa", lambda *_args: None)
    monkeypatch.setattr(chatbot, "build_chat_graph", lambda **_kwargs: Graph())
    output = chatbot.execute_chat_turn(
        db=None, user=SimpleNamespace(role="CITIZEN"), organization=None,
        text="Synthetic question", language="en", history=[],
    )
    assert output["metadata"]["response_status"] == "FALLBACK"
    assert output["metadata"]["safe_error"] == "FALLBACK_UNCLASSIFIED"


def test_provider_final_text_excludes_reasoning_content():
    response = SimpleNamespace(
        content=[
            {"type": "reasoning", "reasoning": "Synthetic private reasoning."},
            {"type": "text", "text": "Synthetic final response."},
        ],
        additional_kwargs={"reasoning_content": "Synthetic private reasoning."},
        response_metadata={"finish_reason": "stop"},
    )
    assert chatbot._response_text(response) == "Synthetic final response."
    assert "private reasoning" not in chatbot._response_text(response).lower()


def test_provider_final_text_strips_inline_think_tags():
    response = SimpleNamespace(
        content="<think>Do not expose this synthetic reasoning.</think>Final synthetic answer.",
        response_metadata={"finish_reason": "stop"},
    )
    assert chatbot._response_text(response) == "Final synthetic answer."


def test_provider_unclosed_think_tag_is_not_presented_as_final_answer():
    response = SimpleNamespace(content="<think>Incomplete synthetic reasoning.", response_metadata={})
    assert chatbot._response_text(response) is None


def test_capability_phrasing_with_policy_or_operational_intent_does_not_use_capability_route():
    policy = chatbot.classify_chat_query("How can you help me find official emergency guidance?", "CITIZEN")
    operational = chatbot.classify_chat_query("How can you help me check my request status?", "CITIZEN")
    assert policy.route == "RAG"
    assert operational.route == "OPERATIONAL"
