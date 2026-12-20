from typing import TypedDict

from langgraph.graph import StateGraph, START, END
from sqlalchemy.orm import Session

from app.ai.agents.location_agent import analyze_request_location
from app.core.safe_tracing import traced


class LocationState(TypedDict):
    request_id: int
    shelter_limit: int
    location_result: dict | None


@traced("workflow.location")
def location_node(state: LocationState, *, db: Session) -> dict:
    """
    Execute the Location Agent with an existing
    database session.
    """

    result = analyze_request_location(
        db=db,
        request_id=state["request_id"],
        shelter_limit=state["shelter_limit"],
    )

    return {
        "location_result": result.model_dump()
    }


def build_location_workflow(db: Session):
    """
    Build the ResQNet Location Agent workflow.

    The caller owns the database session and must
    authorize access to the relief request first.
    """

    def execute_location_node(state: LocationState) -> dict:
        return location_node(state, db=db)

    workflow = StateGraph(LocationState)

    workflow.add_node(
        "location_agent",
        execute_location_node,
    )

    workflow.add_edge(START, "location_agent")
    workflow.add_edge("location_agent", END)

    return workflow.compile()
