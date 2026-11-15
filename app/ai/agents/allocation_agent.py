from typing import TypedDict

from langgraph.graph import StateGraph, START, END
from sqlalchemy.orm import Session

from app.models.models import (
    ReliefRequest,
    Shelter,
    Volunteer,
    User,
    Inventory,
)
from app.ai.agents.shelter_agent import analyze_shelter_request
from app.ai.agents.resource_agent import analyze_resource_request
from app.ai.agents.volunteer_agent import analyze_volunteer_request
from app.schemas.allocation_agent import (
    AllocationAgentResult,
    AllocationShelterRecommendation,
    AllocationResourceRecommendation,
    AllocationVolunteerRecommendation,
)


class AllocationAgentState(TypedDict, total=False):
    request_id: int
    people_count: int
    request_status: str
    requested_quantities: dict[int, int]
    shelter_result: object
    resource_result: object
    volunteer_result: object
    result: AllocationAgentResult


def build_allocation_graph(db: Session):
    """
    Build a recommendation-only LangGraph workflow.

    All actions are read-only.
    No allocation, reservation, approval, or commit occurs.
    """

    def load_request(state: AllocationAgentState) -> dict:
        request_id = state["request_id"]

        if not isinstance(request_id, int) or request_id <= 0:
            raise ValueError("request_id must be positive")

        request = db.get(ReliefRequest, request_id)

        if request is None:
            raise ValueError("Relief request not found")

        if request.people_count is None or request.people_count <= 0:
            raise ValueError("Invalid people_count")

        quantities = state.get("requested_quantities", {})

        if not isinstance(quantities, dict):
            raise ValueError("requested_quantities must be a dictionary")

        for inventory_id, quantity in quantities.items():
            if (
                type(inventory_id) is not int
                or inventory_id <= 0
                or type(quantity) is not int
                or quantity <= 0
            ):
                raise ValueError(
                    "Inventory IDs and requested quantities must "
                    "be positive integers"
                )

        return {
            "people_count": request.people_count,
            "request_status": request.status,
        }

    def inspect_shelters(state: AllocationAgentState) -> dict:
        result = analyze_shelter_request(
            db=db,
            request_id=state["request_id"],
        )
        return {"shelter_result": result}

    def inspect_resources(state: AllocationAgentState) -> dict:
        result = analyze_resource_request(
            db=db,
            request_id=state["request_id"],
        )
        return {"resource_result": result}

    def inspect_volunteers(state: AllocationAgentState) -> dict:
        result = analyze_volunteer_request(
            db=db,
            request_id=state["request_id"],
        )
        return {"volunteer_result": result}

    def prepare_proposal(state: AllocationAgentState) -> dict:
        shelter_result = state["shelter_result"]
        resource_result = state["resource_result"]
        volunteer_result = state["volunteer_result"]

        missing = list(dict.fromkeys(
            shelter_result.missing_information
            + resource_result.missing_information
            + volunteer_result.missing_information
        ))

        # Prefer a shelter accommodating the entire group.
        selected_shelter = None

        for candidate in shelter_result.recommended_shelters:
            if not candidate.can_accommodate:
                continue

            shelter = db.get(Shelter, candidate.shelter_id)

            if shelter is None or shelter.status != "ACTIVE":
                continue

            remaining = (
                shelter.total_capacity - shelter.current_occupancy
            )

            if remaining < state["people_count"]:
                continue

            selected_shelter = AllocationShelterRecommendation(
                shelter_id=shelter.id,
                shelter_name=shelter.name,
                total_capacity=shelter.total_capacity,
                current_occupancy=shelter.current_occupancy,
                required_spaces=state["people_count"],
                reason=candidate.reason,
            )
            break

        if selected_shelter is None:
            missing.append("shelter_with_sufficient_capacity")

        # Select only a verified, available volunteer
        # with an active user account.
        selected_volunteer = None

        for candidate in volunteer_result.recommended_volunteers:
            volunteer = db.get(Volunteer, candidate.volunteer_id)

            if volunteer is None:
                continue

            user = db.get(User, volunteer.user_id)

            if (
                user is None
                or not user.is_active
                or volunteer.verification_status != "VERIFIED"
                or volunteer.availability_status != "AVAILABLE"
            ):
                continue

            selected_volunteer = AllocationVolunteerRecommendation(
                volunteer_id=volunteer.id,
                verification_status="VERIFIED",
                availability_status="AVAILABLE",
                reason=candidate.reason,
            )
            break

        if selected_volunteer is None:
            missing.append("matching_verified_volunteer")

        # Resource quantities must be explicitly supplied.
        # Never derive quantities from people_count.
        quantities = state.get("requested_quantities", {})
        selected_resources = []

        matched_inventory = {
            item.inventory_id: item
            for item in resource_result.recommended_resources
        }

        for inventory_id, quantity in quantities.items():
            candidate = matched_inventory.get(inventory_id)

            if candidate is None:
                raise ValueError(
                    f"Inventory {inventory_id} is not a "
                    "verified resource match for this request"
                )

            inventory = db.get(Inventory, inventory_id)

            if inventory is None:
                raise ValueError("Inventory no longer exists")

            available = inventory.available_quantity

            if available is None or quantity > available:
                raise ValueError(
                    f"Insufficient inventory for {inventory_id}"
                )

            selected_resources.append(
                AllocationResourceRecommendation(
                    inventory_id=inventory.id,
                    resource_id=candidate.resource_id,
                    resource_name=candidate.resource_name,
                    requested_quantity=quantity,
                    available_quantity=available,
                    unit=candidate.unit,
                    reason=(
                        "Quantity explicitly supplied for "
                        "human review. Inventory availability "
                        "must be rechecked before execution."
                    ),
                )
            )

        if quantities:
            unmatched = set(matched_inventory) - set(quantities)

            if not unmatched:
                missing = [
                    item for item in missing
                    if item != "requested_quantities"
                ]

        summary = (
            "Read-only relief allocation proposal. "
            "Shelter, resource and volunteer recommendations "
            "require authorized human review. "
            "Availability must be revalidated before execution."
        )

        result = AllocationAgentResult(
            request_id=state["request_id"],
            people_count=state["people_count"],
            request_status=state["request_status"],
            shelter=selected_shelter,
            volunteer=selected_volunteer,
            resources=selected_resources,
            recommendation_summary=summary,
            missing_information=list(dict.fromkeys(missing)),
            requires_human_approval=True,
            allocation_created=False,
            inventory_reserved=False,
            shelter_occupancy_updated=False,
        )

        return {"result": result}

    graph = StateGraph(AllocationAgentState)

    graph.add_node("load_request", load_request)
    graph.add_node("inspect_shelters", inspect_shelters)
    graph.add_node("inspect_resources", inspect_resources)
    graph.add_node("inspect_volunteers", inspect_volunteers)
    graph.add_node("prepare_proposal", prepare_proposal)

    graph.add_edge(START, "load_request")
    graph.add_edge("load_request", "inspect_shelters")
    graph.add_edge("inspect_shelters", "inspect_resources")
    graph.add_edge("inspect_resources", "inspect_volunteers")
    graph.add_edge("inspect_volunteers", "prepare_proposal")
    graph.add_edge("prepare_proposal", END)

    return graph.compile()


def analyze_allocation_request(
    db: Session,
    request_id: int,
    requested_quantities: dict[int, int] | None = None,
) -> AllocationAgentResult:
    """
    Generate an allocation recommendation.

    requested_quantities maps:
        inventory_id -> explicitly requested quantity

    No database mutations or external side effects.
    """

    graph = build_allocation_graph(db)

    final_state = graph.invoke({
        "request_id": request_id,
        "requested_quantities": (
            requested_quantities
            if requested_quantities is not None
            else {}
        ),
    })

    return AllocationAgentResult.model_validate(
        final_state["result"]
    )
