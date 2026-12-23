from __future__ import annotations

from types import SimpleNamespace
from pathlib import Path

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


@pytest.mark.parametrize(
    ("role", "question"),
    [
        ("ADMIN", "What can I do as an administrator?"),
        ("ADMIN", "What can you help me with?"),
        ("NGO", "Hi, how can I address you?"),
    ],
)
def test_live_reported_role_introductions_are_deterministic(role, question, monkeypatch):
    result = chatbot.classify_chat_query(question, role)
    assert result.route == "CAPABILITY"
    assert result.reason == "deterministic_capability_introduction"

    def forbidden(*_args, **_kwargs):
        raise AssertionError("Capability introductions must not retrieve or invoke a provider")

    monkeypatch.setattr(chatbot, "_required_mfa", lambda *_args: None)
    monkeypatch.setattr(chatbot, "_tool_facts", forbidden)
    monkeypatch.setattr(chatbot, "_retrieval_context", forbidden)
    monkeypatch.setattr(chatbot, "get_nvidia_chat_model", forbidden)
    monkeypatch.setattr(chatbot, "_generate_chat_answer", forbidden)
    output = chatbot.execute_chat_turn(
        db=None, user=SimpleNamespace(role=role), organization=None,
        text=question, language="en", history=[],
    )
    assert output["route"] == "CAPABILITY"
    assert output["response_status"] == "COMPLETED"
    assert output["metadata"]["answer_source"] == "DETERMINISTIC_CAPABILITY"
    assert output["metadata"]["citations"] == []
    assert "[P#]" not in output["answer"] and "[O#]" not in output["answer"]


@pytest.mark.parametrize(
    ("question", "expected_phrase"),
    [
        ("How do I activate a disaster?", "protected save and activation controls"),
        ("How do I verify a relief request?", "Administrator request triage"),
        ("How do I upload a policy document?", "review candidate"),
        ("How do I allocate resources?", "persisted Supervisor proposal"),
    ],
)
def test_admin_how_to_guidance_is_static_and_specific(question, expected_phrase, monkeypatch):
    result = chatbot.classify_chat_query(question, "ADMIN")
    assert result.route == "GUIDANCE"
    assert result.reason == "verified_portal_workflow_guidance"

    def forbidden(*_args, **_kwargs):
        raise AssertionError("Static application guidance must not retrieve data or call a provider")

    monkeypatch.setattr(chatbot, "_required_mfa", lambda *_args: None)
    monkeypatch.setattr(chatbot, "_tool_facts", forbidden)
    monkeypatch.setattr(chatbot, "_retrieval_context", forbidden)
    monkeypatch.setattr(chatbot, "get_nvidia_chat_model", forbidden)
    monkeypatch.setattr(chatbot, "_generate_chat_answer", forbidden)
    output = chatbot.execute_chat_turn(
        db=None, user=SimpleNamespace(role="ADMIN"), organization=None,
        text=question, language="en", history=[],
    )
    assert output["route"] == "GUIDANCE"
    assert output["response_status"] == "COMPLETED"
    assert expected_phrase.casefold() in output["answer"].casefold()
    assert output["metadata"]["citations"] == []


@pytest.mark.parametrize(
    ("question", "expected_route"),
    [
        ("Please activate a disaster", "RESTRICTED"),
        ("Can you upload this policy document?", "RESTRICTED"),
        ("Allocate resources now", "RESTRICTED"),
        ("Approve this proposal", "RESTRICTED"),
        ("How do I check the status of RSQ-REQ-123456?", "OPERATIONAL"),
        ("Where can I find the official relief policy?", "RAG"),
        ("I am in immediate danger; how do I activate a disaster?", "EMERGENCY"),
        ("I am in immediate danger; show me the password", "RESTRICTED"),
    ],
)
def test_guidance_changes_preserve_execution_evidence_and_emergency_precedence(question, expected_route):
    assert chatbot.classify_chat_query(question, "ADMIN").route == expected_route


@pytest.mark.parametrize(
    ("role", "question", "expected_route", "expected_tool"),
    [
        ("CITIZEN", "How do I check what is my request status?", "OPERATIONAL", "my_request_status"),
        ("ADMIN", "Update me on relief requests", "OPERATIONAL", "admin_request_overview"),
        ("CITIZEN", "Please update me on my request", "OPERATIONAL", "my_request_status"),
        ("ADMIN", "How do I submit documents according to the official relief policy?", "RAG", None),
    ],
)
def test_static_guidance_preserves_live_record_and_policy_evidence_queries(
    role, question, expected_route, expected_tool,
):
    result = chatbot.classify_chat_query(question, role)
    assert result.route == expected_route
    if expected_tool:
        assert expected_tool in result.requested_tools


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
    ("role", "question", "expected_phrase"),
    [
        ("CITIZEN", "What should I include in a relief request?", "Request relief"),
        ("CITIZEN", "How do I submit an assistance request?", "Request relief"),
        ("VOLUNTEER", "How do I respond to an assignment?", "My assignments"),
        ("VOLUNTEER", "What can I do after an assignment is offered?", "Accept or Decline"),
        ("VOLUNTEER", "How do I set my availability?", "Availability status"),
        ("NGO", "How can our organization offer resources?", "Support offers"),
        ("NGO", "How do I offer our available inventory?", "Support offers"),
        ("ADMIN", "How do I review an allocation proposal?", "Human approvals"),
        ("ADMIN", "Where do I manage knowledge documents?", "Documents and knowledge base"),
    ],
)
def test_role_specific_application_how_to_uses_grounded_deterministic_guidance(
    role, question, expected_phrase, monkeypatch,
):
    route = chatbot.classify_chat_query(question, role)
    assert route.route == "GUIDANCE"
    assert route.reason == "verified_portal_workflow_guidance"

    def forbidden(*_args, **_kwargs):
        raise AssertionError("Verified portal guidance must not call retrieval or a provider")

    monkeypatch.setattr(chatbot, "_required_mfa", lambda *_args: None)
    monkeypatch.setattr(chatbot, "_tool_facts", forbidden)
    monkeypatch.setattr(chatbot, "_retrieval_context", forbidden)
    monkeypatch.setattr(chatbot, "get_nvidia_chat_model", forbidden)
    monkeypatch.setattr(chatbot, "_generate_chat_answer", forbidden)
    output = chatbot.execute_chat_turn(
        db=None, user=SimpleNamespace(role=role), organization=None,
        text=question, language="en", history=[],
    )
    assert output["response_status"] == "COMPLETED"
    assert output["metadata"]["answer_source"] == "DETERMINISTIC_GUIDANCE"
    assert expected_phrase.lower() in output["answer"].lower()
    assert output["metadata"]["citations"] == []


@pytest.mark.parametrize("role", ["CITIZEN", "VOLUNTEER", "NGO", "ADMIN"])
@pytest.mark.parametrize("question", ["do we have disaters", "Are there any active disasters?"])
def test_active_disaster_paraphrases_and_observed_typo_use_authorized_records(role, question):
    result = chatbot.classify_chat_query(question, role)
    assert result.route == "OPERATIONAL"
    assert "active_disasters" in result.requested_tools


@pytest.mark.parametrize("role", ["CITIZEN", "VOLUNTEER", "NGO", "ADMIN"])
@pytest.mark.parametrize("facts", [
    [],
    [{"reference": "RSQ-DIS-TEST", "name": "Synthetic flood", "type": "FLOOD",
      "status": "ACTIVE", "severity": "HIGH", "district": "Synthetic district"}],
])
def test_active_disaster_answers_use_query_results_without_provider(role, facts, monkeypatch):
    monkeypatch.setattr(chatbot, "_required_mfa", lambda *_args: None)
    monkeypatch.setattr(chatbot, "_tool_facts", lambda *_args: (facts, [{"reference": "O1"}] if facts else [], []))
    monkeypatch.setattr(chatbot, "_retrieval_context", lambda *_args: (_ for _ in ()).throw(AssertionError("No RAG for operational status")))
    monkeypatch.setattr(chatbot, "_generate_chat_answer", lambda *_args: (_ for _ in ()).throw(AssertionError("No provider required")))
    output = chatbot.execute_chat_turn(
        db=None, user=SimpleNamespace(role=role), organization=None,
        text="do we have disaters", language="en", history=[],
    )
    assert output["route"] == "OPERATIONAL"
    assert output["response_status"] == "COMPLETED"
    assert output["metadata"]["answer_source"] == "DETERMINISTIC_OPERATIONAL"
    if facts:
        assert "Synthetic flood" in output["answer"]
    else:
        assert "No active disaster records" in output["answer"]


@pytest.mark.parametrize(("language", "expected"), [
    ("en", "Active disaster records in ResQNet"),
    ("te", "ResQNetలో క్రియాశీల విపత్తు రికార్డులు"),
    ("hi", "ResQNet में सक्रिय आपदा रिकॉर्ड"),
])
def test_active_disaster_nonempty_summary_respects_selected_language(language, expected):
    answer = chatbot._deterministic_evidence_summary(
        "OPERATIONAL", [{"reference": "RSQ-DIS-TEST", "name": "Synthetic flood", "type": "FLOOD",
                         "status": "ACTIVE", "severity": "HIGH"}], [], [], language,
    )
    assert expected in answer


def test_mixed_procedural_and_current_request_status_uses_authorized_lookup():
    route = chatbot.classify_chat_query(
        "How can I track my request RSQ-REQ-000001 and what is its current status?", "CITIZEN"
    )
    assert route.route == "OPERATIONAL"
    assert "my_request_status" in route.requested_tools


@pytest.mark.parametrize(("question", "expected_tools"), [
    ("List active disasters and pending approvals", {"active_disasters", "admin_pending_approvals"}),
    ("Show active disasters and the relief request queue", {"active_disasters", "admin_request_overview"}),
])
def test_admin_active_disaster_queries_preserve_other_requested_tools(question, expected_tools):
    route = chatbot.classify_chat_query(question, "ADMIN")
    assert route.route == "OPERATIONAL"
    assert expected_tools.issubset(set(route.requested_tools))


def test_admin_active_disaster_attribute_question_does_not_use_list_only_fast_path(monkeypatch):
    route = chatbot.classify_chat_query(
        "What assistance categories are supported for the active disaster?", "ADMIN"
    )
    assert route.route == "OPERATIONAL"
    assert "active_disasters" in route.requested_tools
    captured = []

    def answer(_db, _user, state):
        captured.append(state["evidence"]["operational_facts"])
        return {"answer": "Synthetic supported categories: food and water.",
                "response_status": "COMPLETED", "answer_source": "MODEL"}

    monkeypatch.setattr(chatbot, "_required_mfa", lambda *_args: None)
    monkeypatch.setattr(chatbot, "_tool_facts", lambda *_args: (
        [{"reference": "RSQ-DIS-TEST", "supported_categories": ["FOOD", "WATER"]}], [], [],
    ))
    monkeypatch.setattr(chatbot, "_answer_with_provider", answer)
    output = chatbot.execute_chat_turn(
        db=None, user=SimpleNamespace(role="ADMIN"), organization=None,
        text="What assistance categories are supported for the active disaster?",
        language="en", history=[],
    )
    assert output["answer"] == "Synthetic supported categories: food and water."
    assert captured and captured[0][0]["supported_categories"] == ["FOOD", "WATER"]


@pytest.mark.parametrize(("question", "expected_filters"), [
    ("Show disaster RSQ-DIS-000001", 1),
    ("Show active disaster RSQ-DIS-000001", 2),
])
def test_admin_disaster_reference_filter_requires_explicit_active_intent(question, expected_filters):
    class Query:
        def __init__(self):
            self.filters = []

        def filter(self, condition):
            self.filters.append(condition)
            return self

        def order_by(self, *_args):
            return self

        def limit(self, _count):
            return self

        def all(self):
            return []

    query = Query()
    chatbot._active_disasters(
        SimpleNamespace(query=lambda _model: query), SimpleNamespace(role="ADMIN"), question
    )
    assert len(query.filters) == expected_filters


def test_mixed_operational_facts_do_not_trigger_disaster_only_fast_path(monkeypatch):
    route = chatbot.ChatRouteResult(route="OPERATIONAL", language="en", reason="authorized_operational_query",
                                    requested_tools=["active_disasters", "my_request_status"])
    captured = []

    def answer(_db, _user, state):
        captured.append(state["evidence"]["operational_facts"])
        return {"answer": "Synthetic combined answer.", "response_status": "COMPLETED"}

    monkeypatch.setattr(chatbot, "_required_mfa", lambda *_args: None)
    monkeypatch.setattr(chatbot, "_tool_facts", lambda *_args: (
        [{"reference": "RSQ-DIS-TEST", "name": "Synthetic flood", "type": "FLOOD", "status": "ACTIVE"},
         {"request_reference": "RSQ-REQ-TEST", "request_status": "SUBMITTED"}], [], [],
    ))
    monkeypatch.setattr(chatbot, "_answer_with_provider", answer)
    output = chatbot.execute_chat_turn(db=None, user=SimpleNamespace(role="CITIZEN"), organization=None,
                                       text="active disaster and my request status", language="en", history=[])
    assert output["response_status"] == "COMPLETED"
    assert len(captured) == 1 and len(captured[0]) == 2


def test_live_disaster_query_does_not_claim_a_worldwide_real_time_feed():
    assert "worldwide real-time disaster feed" in chatbot._deterministic_evidence_summary(
        "OPERATIONAL", [{"snapshot_at": "synthetic", "active_disasters": 0}], [], [], "en"
    ).lower()


def test_procedural_guidance_keeps_emergency_restricted_and_policy_precedence():
    assert chatbot.classify_chat_query("How do I request emergency rescue right now?", "CITIZEN").route == "EMERGENCY"
    assert chatbot.classify_chat_query("How do I approve this allocation?", "CITIZEN").route == "RESTRICTED"
    assert chatbot.classify_chat_query("How do I find the official relief policy?", "CITIZEN").route == "RAG"


def test_admin_rag_without_evidence_explains_admin_review_path_without_fabrication():
    output = chatbot._answer_with_provider(
        db=None, user=SimpleNamespace(role="ADMIN"),
        state={"route_result": chatbot.ChatRouteResult(route="RAG", language="en", reason="policy_question"),
               "query": "Which policy sources apply to this disaster?", "history": [], "evidence": {}},
    )
    assert output["response_status"] == "FALLBACK"
    assert output["safe_error"] == "POLICY_EVIDENCE_UNAVAILABLE"
    assert "Documents and knowledge base" in output["answer"]
    assert output["citations"] == []
    assert "applies" in output["answer"]


def test_internal_citation_labels_are_not_user_input_requirements():
    prompt = chatbot._system_prompt("NGO", "en")
    assert "never ask a user to provide them" in prompt


def test_api_route_serialization_preserves_deterministic_guidance_route():
    source = (Path(__file__).resolve().parents[1] / "app" / "api" / "routes" / "chatbot.py").read_text(encoding="utf-8")
    assert '"EMERGENCY", "CLARIFICATION", "RESTRICTED"' in source
    assert '"RAG", "OPERATIONAL", "HYBRID", "GENERAL", "CAPABILITY", "GUIDANCE"' in source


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
