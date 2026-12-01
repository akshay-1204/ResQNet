
from typing import TypedDict

from langgraph.graph import StateGraph, START, END
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.models import (
    ReliefRequest,
    Resource,
    Inventory,
)
from app.schemas.resource_agent import (
    ResourceRecommendation,
    ResourceAgentResult,
)


class ResourceAgentState(TypedDict, total=False):
    request_id: int
    people_count: int
    assistance_required: list[str]
    missing_information: list[str]
    result: ResourceAgentResult


def build_resource_graph(db: Session):
    """
    Build the read-only Resource Agent LangGraph.

    Inventory is inspected, never allocated or modified.
    """

    def load_request(state: ResourceAgentState) -> dict:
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

        # The existing application stores assistance as JSON.
        # Validate its structure instead of guessing categories.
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

        # No explicit item quantities are stored in the
        # current ReliefRequest model.
        if categories:
            missing.append("requested_quantities")

        return {
            "people_count": request.people_count,
            "assistance_required": categories,
            "missing_information": missing,
        }

    def match_resources(state: ResourceAgentState) -> dict:
        categories = state["assistance_required"]
        missing = list(state["missing_information"])

        recommendations = []
        matched_categories = set()

        if categories:
            # Match exact normalized resource categories.
            # Do not invent mappings between assistance types
            # and resource categories.
            inventory_rows = (
                db.query(Inventory, Resource)
                .join(
                    Resource,
                    Inventory.resource_id == Resource.id,
                )
                .filter(
                    func.upper(
                        func.trim(Resource.category)
                    ).in_(categories)
                )
                .order_by(
                    Resource.category.asc(),
                    Resource.resource_name.asc(),
                    Inventory.organization_id.asc(),
                    Inventory.id.asc(),
                )
                .all()
            )

            for inventory, resource in inventory_rows:
                category = resource.category.strip().upper()
                matched_categories.add(category)

                available = inventory.available_quantity
                reserved = inventory.reserved_quantity

                if available > 0:
                    reason = (
                        "Matching inventory is reported as "
                        "available. Exact fulfillment cannot "
                        "be determined without requested "
                        "quantity."
                    )
                else:
                    reason = (
                        "No available stock is reported for "
                        "this inventory record."
                    )

                recommendations.append(
                    ResourceRecommendation(
                        resource_id=resource.id,
                        resource_name=resource.resource_name,
                        category=category,
                        unit=resource.unit,
                        organization_id=inventory.organization_id,
                        inventory_id=inventory.id,
                        available_quantity=available,
                        reserved_quantity=reserved,
                        requested_quantity=None,
                        shortage_quantity=None,
                        can_fulfill=None,
                        reason=reason,
                    )
                )

        # Categories without matching inventory are reported
        # explicitly. This does not prove that no supplies
        # exist outside the recorded inventory.
        for category in categories:
            if category not in matched_categories:
                missing.append(
                    f"inventory_for_{category.lower()}"
                )

        result = ResourceAgentResult(
            request_id=state["request_id"],
            people_count=state["people_count"],
            assistance_required=categories,
            recommended_resources=recommendations,
            missing_information=missing,
            insufficient_resources=None,
        )

        return {"result": result}

    graph = StateGraph(ResourceAgentState)

    graph.add_node("load_request", load_request)
    graph.add_node("match_resources", match_resources)

    graph.add_edge(START, "load_request")
    graph.add_edge("load_request", "match_resources")
    graph.add_edge("match_resources", END)

    return graph.compile()


def analyze_resource_request(
    db: Session,
    request_id: int,
) -> ResourceAgentResult:
    """
    Analyze recorded resource availability for a request.

    Does not allocate, reserve, or update inventory.
    """

    graph = build_resource_graph(db)

    final_state = graph.invoke({
        "request_id": request_id,
    })

    return ResourceAgentResult.model_validate(
        final_state["result"]
    )
