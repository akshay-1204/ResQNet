"""Read-only shelter recommendations via Batch 7 authoritative matching."""
from typing import TypedDict
from sqlalchemy.orm import Session
from langgraph.graph import StateGraph, START, END

from app.models.models import ReliefRequest
from app.schemas.shelter_agent import ShelterRecommendation, ShelterAgentResult
from app.services.relief_operations import match_resources
from app.core.safe_tracing import traced


class ShelterAgentState(TypedDict, total=False):
    request_id: int
    request: ReliefRequest
    matching_result: dict
    result: ShelterAgentResult


def build_shelter_graph(db: Session):
    def load_request(state: ShelterAgentState) -> dict:
        request_id = state["request_id"]
        if type(request_id) is not int or request_id <= 0:
            raise ValueError("request_id must be positive")
        request = db.get(ReliefRequest, request_id)
        if request is None:
            raise ValueError("Relief request not found")
        if type(request.people_count) is not int or request.people_count <= 0:
            raise ValueError("Invalid people_count")
        return {"request": request}

    def query_authoritative_matches(state: ShelterAgentState) -> dict:
        return {"matching_result": match_resources(db, state["request"], limit=100)}

    def prepare_result(state: ShelterAgentState) -> dict:
        request = state["request"]
        candidates = [c for c in state["matching_result"].get("candidates", []) if c.get("kind") == "SHELTER"]
        recommendations = [ShelterRecommendation(
            shelter_id=c["shelter_id"], name=c["shelter_name"], address=c["address"],
            available_capacity=c["available_capacity"], requested_people=request.people_count,
            can_accommodate=c["available_capacity"] >= request.people_count,
            facilities=c.get("facilities", []), distance_km=c.get("distance_km"),
            organization_id=c.get("organization_id"), total_capacity=c["total_capacity"],
            current_occupancy=c["current_occupancy"], reserved_occupancy=c["reserved_occupancy"],
            accessibility=c.get("accessibility", {}), reasons=c.get("reasons", []),
            limitations=c.get("limitations", []),
            reason=("Capacity and operational suitability checked by Batch 7 matching service."),
        ) for c in candidates]
        recommendations.sort(key=lambda item: (not item.can_accommodate, item.distance_km is None,
            item.distance_km if item.distance_km is not None else float("inf"), item.shelter_id))
        missing = []
        if request.latitude is None or request.longitude is None or not request.location_confirmed:
            missing.append("gps_coordinates")
        if not recommendations:
            missing.append("eligible_operational_shelter")
        result = ShelterAgentResult(
            request_id=request.id, people_count=request.people_count,
            recommended_shelters=recommendations,
            insufficient_capacity=not any(r.can_accommodate for r in recommendations),
            missing_information=missing,
        )
        return {"result": result}

    graph = StateGraph(ShelterAgentState)
    graph.add_node("load_request", load_request)
    graph.add_node("query_authoritative_matches", query_authoritative_matches)
    graph.add_node("prepare_result", prepare_result)
    graph.add_edge(START, "load_request")
    graph.add_edge("load_request", "query_authoritative_matches")
    graph.add_edge("query_authoritative_matches", "prepare_result")
    graph.add_edge("prepare_result", END)
    return graph.compile()


@traced("agent.shelter")
def analyze_shelter_request(db: Session, request_id: int, shelter_limit: int = 5) -> ShelterAgentResult:
    if shelter_limit <= 0:
        raise ValueError("shelter_limit must be greater than zero")
    state = build_shelter_graph(db).invoke({"request_id": request_id})
    result = ShelterAgentResult.model_validate(state["result"])
    result.recommended_shelters = result.recommended_shelters[:shelter_limit]
    return result
