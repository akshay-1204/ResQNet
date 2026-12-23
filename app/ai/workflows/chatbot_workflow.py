"""Bounded, read-only LangGraph for conversational assistance.

Operational tools are selected by deterministic application code before any
model request. The graph never resumes or mutates the allocation workflow.
"""
from __future__ import annotations

from typing import Any, Callable, TypedDict

from langgraph.graph import END, START, StateGraph

from app.schemas.chatbot import ChatRouteResult


class ChatState(TypedDict, total=False):
    query: str
    role: str
    requested_language: str
    history: list[dict[str, str]]
    route_result: ChatRouteResult
    evidence: dict[str, Any]
    answer: str
    citations: list[dict[str, Any]]
    operational_sources: list[dict[str, Any]]
    operational_facts: list[dict[str, Any]]
    limitations: list[str]
    response_status: str
    safe_error: str | None
    answer_source: str | None


def build_chat_graph(
    *,
    classify: Callable[[ChatState], dict],
    gather: Callable[[ChatState], dict],
    answer: Callable[[ChatState], dict],
    static_answer: Callable[[ChatState], dict],
):
    graph = StateGraph(ChatState)
    graph.add_node("classify", classify)
    graph.add_node("gather_authorized_evidence", gather)
    graph.add_node("draft_grounded_response", answer)
    graph.add_node("deterministic_response", static_answer)
    graph.add_edge(START, "classify")

    def route(state: ChatState) -> str:
        selected = state["route_result"].route
        if selected in {"CAPABILITY", "GUIDANCE", "EMERGENCY", "RESTRICTED", "CLARIFICATION"}:
            return "deterministic_response"
        return "gather_authorized_evidence"

    graph.add_conditional_edges("classify", route)
    graph.add_edge("gather_authorized_evidence", "draft_grounded_response")
    graph.add_edge("draft_grounded_response", END)
    graph.add_edge("deterministic_response", END)
    return graph.compile()
