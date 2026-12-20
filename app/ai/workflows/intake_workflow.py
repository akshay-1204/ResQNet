
from typing import TypedDict

from langgraph.graph import StateGraph, START, END

from app.ai.agents.intake_agent import (
    analyze_emergency_request,
)
from app.core.safe_tracing import traced


class IntakeState(TypedDict):
    description: str
    intake_result: dict | None


@traced("workflow.intake")
def intake_node(state: IntakeState) -> dict:
    """
    Execute the Intake Agent and update graph state.
    """

    result = analyze_emergency_request(
        state["description"]
    )

    return {
        "intake_result": result.model_dump()
    }


def build_intake_workflow():
    """
    Build the first ResQNet LangGraph workflow.
    """

    workflow = StateGraph(IntakeState)

    workflow.add_node("intake_agent", intake_node)

    workflow.add_edge(START, "intake_agent")
    workflow.add_edge("intake_agent", END)

    return workflow.compile()


intake_workflow = build_intake_workflow()
