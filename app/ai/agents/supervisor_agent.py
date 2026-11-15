from typing import TypedDict

from langgraph.graph import StateGraph, START, END
from sqlalchemy.orm import Session

from app.models.models import ReliefRequest, User

from app.ai.agents.location_agent import analyze_request_location
from app.ai.agents.shelter_agent import analyze_shelter_request
from app.ai.agents.resource_agent import analyze_resource_request
from app.ai.agents.volunteer_agent import analyze_volunteer_request
from app.ai.agents.allocation_agent import analyze_allocation_request
from app.ai.agents.policy_agent import analyze_policy_request

from app.schemas.location import LocationResult
from app.schemas.shelter_agent import ShelterAgentResult
from app.schemas.resource_agent import ResourceAgentResult
from app.schemas.volunteer_agent import VolunteerAgentResult
from app.schemas.allocation_agent import AllocationAgentResult
from app.schemas.policy_agent import PolicyAgentResult

from app.schemas.supervisor_agent import (
    SupervisorAgentInput,
    SupervisorAgentResult,
)


ALLOWED_ROLES = {"ADMIN", "RELIEF_COORDINATOR"}


class SupervisorAgentState(TypedDict, total=False):
    request_id: int
    requested_quantities: dict[int, int]
    policy_document_id: int | None
    policy_question: str | None
    current_user: User

    request_status: str

    location_result: LocationResult
    shelter_result: ShelterAgentResult
    resource_result: ResourceAgentResult
    volunteer_result: VolunteerAgentResult
    allocation_result: AllocationAgentResult
    policy_result: PolicyAgentResult | None

    result: SupervisorAgentResult


def build_supervisor_graph(db: Session):
    """
    Build the ResQNet Supervisor LangGraph.

    The Supervisor coordinates existing specialized agents.

    It does not:
    - Approve relief requests
    - Create allocations
    - Reserve inventory
    - Modify shelter occupancy
    - Assign volunteers
    - Send notifications

    Authorization is checked before specialized agents run.
    """

    def validate_request(state: SupervisorAgentState) -> dict:
        request_id = state["request_id"]

        if (
            type(request_id) is not int
            or request_id <= 0
        ):
            raise ValueError("request_id must be positive")

        current_user = state.get("current_user")

        if current_user is None:
            raise PermissionError(
                "Authentication is required"
            )

        user_id = getattr(current_user, "id", None)

        if type(user_id) is not int or user_id <= 0:
            raise PermissionError(
                "Invalid authenticated user"
            )

        # Use the stored database identity and role.
        authorized_user = db.get(User, user_id)

        if (
            authorized_user is None
            or not authorized_user.is_active
            or authorized_user.role not in ALLOWED_ROLES
        ):
            raise PermissionError(
                "Only active administrators and relief "
                "coordinators can run the Supervisor"
            )

        relief_request = db.get(
            ReliefRequest,
            request_id,
        )

        if relief_request is None:
            raise ValueError(
                f"Relief request {request_id} not found"
            )

        if (
            relief_request.people_count is None
            or relief_request.people_count <= 0
        ):
            raise ValueError(
                "Relief request has invalid people_count"
            )

        return {
            "request_status": relief_request.status,
            "current_user": authorized_user,
        }

    def run_location_agent(state: SupervisorAgentState) -> dict:
        result = analyze_request_location(
            db=db,
            request_id=state["request_id"],
        )

        return {"location_result": result}

    def run_shelter_agent(state: SupervisorAgentState) -> dict:
        result = analyze_shelter_request(
            db=db,
            request_id=state["request_id"],
        )

        return {"shelter_result": result}

    def run_resource_agent(state: SupervisorAgentState) -> dict:
        result = analyze_resource_request(
            db=db,
            request_id=state["request_id"],
        )

        return {"resource_result": result}

    def run_volunteer_agent(state: SupervisorAgentState) -> dict:
        result = analyze_volunteer_request(
            db=db,
            request_id=state["request_id"],
        )

        return {"volunteer_result": result}

    def run_allocation_agent(state: SupervisorAgentState) -> dict:
        result = analyze_allocation_request(
            db=db,
            request_id=state["request_id"],
            requested_quantities=state.get(
                "requested_quantities",
                {},
            ),
        )

        return {"allocation_result": result}

    def route_policy(state: SupervisorAgentState) -> str:
        if (
            state.get("policy_document_id") is not None
            and state.get("policy_question") is not None
        ):
            return "policy"

        return "skip_policy"

    def run_policy_agent(state: SupervisorAgentState) -> dict:
        result = analyze_policy_request(
            db=db,
            request_id=state["request_id"],
            document_id=state["policy_document_id"],
            question=state["policy_question"],
            current_user=state["current_user"],
        )

        return {"policy_result": result}

    def prepare_supervisor_result(
        state: SupervisorAgentState,
    ) -> dict:
        location = state["location_result"]
        shelter = state["shelter_result"]
        resource = state["resource_result"]
        volunteer = state["volunteer_result"]
        allocation = state["allocation_result"]
        policy = state.get("policy_result")

        missing = []

        for agent_result in (
            location,
            shelter,
            resource,
            volunteer,
            allocation,
        ):
            missing.extend(
                agent_result.missing_information
            )

        if policy is not None:
            missing.extend(
                policy.missing_information
            )

        # Preserve order while eliminating duplicate entries.
        missing = list(dict.fromkeys(missing))

        shelter_available = allocation.shelter is not None
        volunteer_available = allocation.volunteer is not None

        summary = (
            "ResQNet Supervisor completed the available "
            "relief request analyses. "
            f"Shelter candidate selected: {shelter_available}. "
            f"Volunteer candidate selected: {volunteer_available}. "
            f"Explicitly quantified resource recommendations: "
            f"{len(allocation.resources)}. "
            "All recommendations require authorized human "
            "review. Availability and approval status must "
            "be rechecked before execution."
        )

        result = SupervisorAgentResult(
            request_id=state["request_id"],
            request_status=state["request_status"],
            location=location,
            shelter=shelter,
            resource=resource,
            volunteer=volunteer,
            allocation=allocation,
            policy=policy,
            missing_information=missing,
            recommendation_summary=summary,
            requires_human_approval=True,
            allocation_created=False,
            inventory_reserved=False,
            notification_sent=False,
        )

        return {"result": result}

    graph = StateGraph(SupervisorAgentState)

    graph.add_node(
        "validate_request",
        validate_request,
    )
    graph.add_node(
        "location_agent",
        run_location_agent,
    )
    graph.add_node(
        "shelter_agent",
        run_shelter_agent,
    )
    graph.add_node(
        "resource_agent",
        run_resource_agent,
    )
    graph.add_node(
        "volunteer_agent",
        run_volunteer_agent,
    )
    graph.add_node(
        "allocation_agent",
        run_allocation_agent,
    )
    graph.add_node(
        "policy_agent",
        run_policy_agent,
    )
    graph.add_node(
        "prepare_result",
        prepare_supervisor_result,
    )

    graph.add_edge(START, "validate_request")
    graph.add_edge(
        "validate_request",
        "location_agent",
    )
    graph.add_edge(
        "location_agent",
        "shelter_agent",
    )
    graph.add_edge(
        "shelter_agent",
        "resource_agent",
    )
    graph.add_edge(
        "resource_agent",
        "volunteer_agent",
    )
    graph.add_edge(
        "volunteer_agent",
        "allocation_agent",
    )

    graph.add_conditional_edges(
        "allocation_agent",
        route_policy,
        {
            "policy": "policy_agent",
            "skip_policy": "prepare_result",
        },
    )

    graph.add_edge(
        "policy_agent",
        "prepare_result",
    )

    graph.add_edge("prepare_result", END)

    return graph.compile()


def analyze_supervisor_request(
    db: Session,
    request_id: int,
    current_user: User,
    requested_quantities: dict[int, int] | None = None,
    policy_document_id: int | None = None,
    policy_question: str | None = None,
) -> SupervisorAgentResult:
    """
    Analyze a relief request using the Supervisor.

    This is a recommendation-only workflow.

    The calling API must supply the authenticated user.
    """

    validated_input = SupervisorAgentInput(
        request_id=request_id,
        requested_quantities=(
            requested_quantities
            if requested_quantities is not None
            else {}
        ),
        policy_document_id=policy_document_id,
        policy_question=policy_question,
    )

    graph = build_supervisor_graph(db)

    final_state = graph.invoke({
        "request_id": validated_input.request_id,
        "requested_quantities": (
            validated_input.requested_quantities
        ),
        "policy_document_id": (
            validated_input.policy_document_id
        ),
        "policy_question": (
            validated_input.policy_question
        ),
        "current_user": current_user,
    })

    return SupervisorAgentResult.model_validate(
        final_state["result"]
    )
