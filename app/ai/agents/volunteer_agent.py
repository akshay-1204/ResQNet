"""Volunteer recommendations backed by Batch 7 eligibility and matching."""
from typing import TypedDict
from sqlalchemy.orm import Session
from langgraph.graph import StateGraph, START, END

from app.models.models import ReliefRequest
from app.schemas.volunteer_agent import VolunteerRecommendation, VolunteerAgentResult
from app.services.relief_operations import match_resources
from app.core.safe_tracing import traced


def normalize_skills(raw_skills):
    """Normalize declared skill formats without inferring qualifications."""
    if isinstance(raw_skills, list):
        values = [value for value in raw_skills if isinstance(value, str)]
    elif isinstance(raw_skills, dict):
        values = [key for key, enabled in raw_skills.items() if isinstance(key, str) and enabled is True]
    else:
        return []
    return list(dict.fromkeys(value.strip().upper() for value in values if value.strip()))


class VolunteerAgentState(TypedDict, total=False):
    request_id: int
    request: ReliefRequest
    matching_result: dict
    result: VolunteerAgentResult


def build_volunteer_graph(db: Session):
    def load_request(state: VolunteerAgentState) -> dict:
        request_id = state["request_id"]
        if type(request_id) is not int or request_id <= 0:
            raise ValueError("request_id must be positive")
        request = db.get(ReliefRequest, request_id)
        if request is None:
            raise ValueError("Relief request not found")
        return {"request": request}

    def query_authoritative_matches(state: VolunteerAgentState) -> dict:
        return {"matching_result": match_resources(db, state["request"], limit=100)}

    def prepare_result(state: VolunteerAgentState) -> dict:
        request = state["request"]
        categories = request.assistance_type if isinstance(request.assistance_type, list) else [request.assistance_type]
        candidates = [c for c in state["matching_result"].get("candidates", []) if c.get("kind") == "VOLUNTEER"]
        recommendations = [VolunteerRecommendation(
            volunteer_id=c["volunteer_id"], user_id=c["user_id"],
            organization_id=c.get("organization_id"), skills=c.get("skills", []),
            matched_skills=c.get("matched_skills", []), availability_status="AVAILABLE",
            verification_status="VERIFIED", match_score=len(c.get("matched_skills", [])),
            public_reference_id=c.get("reference"), available_capacity=c.get("available_capacity", 0),
            distance_km=c.get("distance_km"), location_uncertain=c.get("location_uncertain", True),
            active_assignments=c.get("active_assignments", 0), reasons=c.get("reasons", []),
            limitations=c.get("limitations", []),
            reason="Eligibility, disaster declaration, skill, workload and operational area were checked by Batch 7 matching service.",
        ) for c in candidates]
        recommendations.sort(key=lambda r: (-r.match_score, r.distance_km is None,
            r.distance_km if r.distance_km is not None else float("inf"), r.volunteer_id))
        result = VolunteerAgentResult(
            request_id=request.id, assistance_required=[str(x).upper() for x in categories if x],
            recommended_volunteers=recommendations,
            missing_information=[] if recommendations else ["eligible_disaster_available_volunteer"],
            no_suitable_volunteers=not recommendations,
        )
        return {"result": result}

    graph = StateGraph(VolunteerAgentState)
    graph.add_node("load_request", load_request)
    graph.add_node("query_authoritative_matches", query_authoritative_matches)
    graph.add_node("prepare_result", prepare_result)
    graph.add_edge(START, "load_request")
    graph.add_edge("load_request", "query_authoritative_matches")
    graph.add_edge("query_authoritative_matches", "prepare_result")
    graph.add_edge("prepare_result", END)
    return graph.compile()


@traced("agent.volunteer")
def analyze_volunteer_request(db: Session, request_id: int, volunteer_limit: int = 5) -> VolunteerAgentResult:
    if volunteer_limit <= 0:
        raise ValueError("volunteer_limit must be greater than zero")
    state = build_volunteer_graph(db).invoke({"request_id": request_id})
    result = VolunteerAgentResult.model_validate(state["result"])
    result.recommended_volunteers = result.recommended_volunteers[:volunteer_limit]
    return result
