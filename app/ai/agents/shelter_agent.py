
from typing import TypedDict

from langgraph.graph import StateGraph, START, END
from sqlalchemy.orm import Session

from app.models.models import ReliefRequest, Shelter
from app.ai.agents.location_agent import find_nearby_shelters
from app.schemas.shelter_agent import (
    ShelterRecommendation,
    ShelterAgentResult,
)


class ShelterAgentState(TypedDict, total=False):
    request_id: int
    people_count: int
    latitude: float | None
    longitude: float | None
    missing_information: list[str]
    result: ShelterAgentResult


def build_shelter_graph(db: Session):
    """
    Build a LangGraph workflow for shelter recommendations.

    The database session is scoped to this workflow.
    No shelter allocation or occupancy updates occur.
    """

    def load_request(state: ShelterAgentState) -> dict:
        request_id = state["request_id"]

        if request_id <= 0:
            raise ValueError("request_id must be positive")

        request = db.get(ReliefRequest, request_id)

        if request is None:
            raise ValueError(
                f"Relief request {request_id} not found"
            )

        if request.people_count is None or request.people_count <= 0:
            raise ValueError(
                "Relief request must have a positive people_count"
            )

        missing = []

        if not request.location or not request.location.strip():
            missing.append("location")

        if request.latitude is None or request.longitude is None:
            missing.append("gps_coordinates")

        return {
            "people_count": request.people_count,
            "latitude": request.latitude,
            "longitude": request.longitude,
            "missing_information": missing,
        }

    def recommend_shelters(state: ShelterAgentState) -> dict:
        people_count = state["people_count"]

        # Examine all active shelters with available capacity,
        # not only the closest five.
        candidate_count = (
            db.query(Shelter)
            .filter(
                Shelter.status == "ACTIVE",
                Shelter.current_occupancy < Shelter.total_capacity,
            )
            .count()
        )

        nearby_shelters = find_nearby_shelters(
            db=db,
            latitude=state["latitude"],
            longitude=state["longitude"],
            limit=max(1, candidate_count),
        )

        recommendations = []

        for shelter in nearby_shelters:
            can_accommodate = (
                shelter.available_capacity >= people_count
            )

            if can_accommodate:
                reason = (
                    "Sufficient capacity for the entire group."
                )
            else:
                reason = (
                    "Insufficient capacity for the entire group; "
                    "partial accommodation may be possible "
                    "subject to approval."
                )

            if shelter.distance_km is None:
                reason += " GPS distance is unavailable."
            else:
                reason += (
                    f" Straight-line distance: "
                    f"{shelter.distance_km:.2f} km."
                )

            recommendations.append(
                ShelterRecommendation(
                    shelter_id=shelter.shelter_id,
                    name=shelter.name,
                    address=shelter.address,
                    available_capacity=shelter.available_capacity,
                    requested_people=people_count,
                    can_accommodate=can_accommodate,
                    facilities=shelter.facilities,
                    distance_km=shelter.distance_km,
                    reason=reason,
                )
            )

        # Rank shelters accommodating the whole group first.
        # Within each group, prefer known shorter distances.
        recommendations.sort(
            key=lambda shelter: (
                not shelter.can_accommodate,
                shelter.distance_km is None,
                shelter.distance_km
                if shelter.distance_km is not None
                else float("inf"),
                shelter.shelter_id,
            )
        )

        insufficient_capacity = not any(
            shelter.can_accommodate
            for shelter in recommendations
        )

        result = ShelterAgentResult(
            request_id=state["request_id"],
            people_count=people_count,
            recommended_shelters=recommendations,
            insufficient_capacity=insufficient_capacity,
            missing_information=state["missing_information"],
        )

        return {"result": result}

    graph = StateGraph(ShelterAgentState)

    graph.add_node("load_request", load_request)
    graph.add_node("recommend_shelters", recommend_shelters)

    graph.add_edge(START, "load_request")
    graph.add_edge("load_request", "recommend_shelters")
    graph.add_edge("recommend_shelters", END)

    return graph.compile()


def analyze_shelter_request(
    db: Session,
    request_id: int,
    shelter_limit: int = 5,
) -> ShelterAgentResult:
    """
    Return ranked shelter recommendations for a relief request.

    Does not reserve places, allocate shelters,
    or change database occupancy.
    """

    if shelter_limit <= 0:
        raise ValueError(
            "shelter_limit must be greater than zero"
        )

    graph = build_shelter_graph(db)

    final_state = graph.invoke({
        "request_id": request_id,
    })

    result = ShelterAgentResult.model_validate(
        final_state["result"]
    )

    # Limit output only after evaluating every candidate.
    result.recommended_shelters = (
        result.recommended_shelters[:shelter_limit]
    )

    return result
