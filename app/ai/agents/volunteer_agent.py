
from typing import Any, TypedDict

from langgraph.graph import StateGraph, START, END
from sqlalchemy.orm import Session

from app.models.models import ReliefRequest, Volunteer, User
from app.schemas.volunteer_agent import (
    VolunteerRecommendation,
    VolunteerAgentResult,
)


class VolunteerAgentState(TypedDict, total=False):
    request_id: int
    assistance_required: list[str]
    missing_information: list[str]
    result: VolunteerAgentResult


def normalize_skills(raw_skills: Any) -> list[str]:
    """
    Normalize supported volunteer skill formats.

    Supported:
    - ["RESCUE", "MEDICAL"]
    - {"RESCUE": True, "MEDICAL": False}

    Unknown formats do not produce inferred skills.
    """

    if isinstance(raw_skills, list):
        values = [
            value
            for value in raw_skills
            if isinstance(value, str)
        ]

    elif isinstance(raw_skills, dict):
        values = [
            key
            for key, enabled in raw_skills.items()
            if isinstance(key, str) and enabled is True
        ]

    else:
        return []

    return list(dict.fromkeys(
        value.strip().upper()
        for value in values
        if value.strip()
    ))


def build_volunteer_graph(db: Session):
    """
    Build a read-only LangGraph Volunteer Agent.

    The agent recommends eligible volunteers but
    does not create assignments or change availability.
    """

    def load_request(state: VolunteerAgentState) -> dict:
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

        assistance = request.assistance_type

        # Older citizen forms stored one category as a string.
        if isinstance(assistance, str):
            assistance = [assistance]

        if not isinstance(assistance, list):
            raise ValueError(
                "assistance_type must be a list of strings"
            )

        if any(
            not isinstance(item, str)
            for item in assistance
        ):
            raise ValueError(
                "assistance_type must contain only strings"
            )

        categories = list(dict.fromkeys(
            item.strip().upper()
            for item in assistance
            if item.strip()
        ))

        missing = []

        if not categories:
            missing.append("assistance_type")

        return {
            "assistance_required": categories,
            "missing_information": missing,
        }

    def match_volunteers(state: VolunteerAgentState) -> dict:
        required = set(state["assistance_required"])
        missing = list(state["missing_information"])

        recommendations = []

        if required:
            # Only verified, available volunteers
            # with active user accounts are eligible.
            eligible_volunteers = (
                db.query(Volunteer)
                .join(
                    User,
                    Volunteer.user_id == User.id,
                )
                .filter(
                    Volunteer.availability_status == "AVAILABLE",
                    Volunteer.verification_status == "VERIFIED",
                    User.is_active.is_(True),
                )
                .order_by(Volunteer.id.asc())
                .all()
            )

            for volunteer in eligible_volunteers:
                skills = normalize_skills(volunteer.skills)

                matched = sorted(
                    required.intersection(skills)
                )

                # Do not recommend volunteers with
                # no explicitly matching skills.
                if not matched:
                    continue

                score = len(matched)

                recommendations.append(
                    VolunteerRecommendation(
                        volunteer_id=volunteer.id,
                        user_id=volunteer.user_id,
                        organization_id=volunteer.organization_id,
                        skills=skills,
                        matched_skills=matched,
                        availability_status=(
                            volunteer.availability_status
                        ),
                        verification_status=(
                            volunteer.verification_status
                        ),
                        match_score=score,
                        reason=(
                            f"Matched {score} explicitly "
                            "recorded skill category(s). "
                            "Training and deployment "
                            "suitability require review."
                        ),
                    )
                )

        # Prefer volunteers matching more categories.
        # Use volunteer ID for deterministic tie-breaking.
        recommendations.sort(
            key=lambda item: (
                -item.match_score,
                item.volunteer_id,
            )
        )

        if required and not recommendations:
            missing.append("matching_volunteers")

        result = VolunteerAgentResult(
            request_id=state["request_id"],
            assistance_required=(
                state["assistance_required"]
            ),
            recommended_volunteers=recommendations,
            missing_information=missing,
            no_suitable_volunteers=(
                len(recommendations) == 0
            ),
        )

        return {"result": result}

    graph = StateGraph(VolunteerAgentState)

    graph.add_node("load_request", load_request)
    graph.add_node("match_volunteers", match_volunteers)

    graph.add_edge(START, "load_request")
    graph.add_edge("load_request", "match_volunteers")
    graph.add_edge("match_volunteers", END)

    return graph.compile()


def analyze_volunteer_request(
    db: Session,
    request_id: int,
    volunteer_limit: int = 5,
) -> VolunteerAgentResult:
    """
    Return ranked, verified volunteer recommendations.

    Does not assign volunteers, update availability,
    or modify other database records.
    """

    if volunteer_limit <= 0:
        raise ValueError(
            "volunteer_limit must be greater than zero"
        )

    graph = build_volunteer_graph(db)

    final_state = graph.invoke({
        "request_id": request_id,
    })

    result = VolunteerAgentResult.model_validate(
        final_state["result"]
    )

    # Rank all eligible matches before limiting output.
    result.recommended_volunteers = (
        result.recommended_volunteers[:volunteer_limit]
    )

    return result
