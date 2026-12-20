from typing import TypedDict

from langgraph.graph import StateGraph, START, END
from sqlalchemy.orm import Session
from contextlib import nullcontext

from app.models.models import Citizen, FraudReview, ReliefRequest, User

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
from app.services.retrieval_service import redact_sensitive_query
from app.core.safe_tracing import record_routing, trace_operation, traced


ALLOWED_ROLES = {"ADMIN", "RELIEF_COORDINATOR"}


def _run_specialist(agent_name: str, operation, *args, **kwargs):
    """Attach an allowlisted agent label without changing exception behavior."""
    try:
        return operation(*args, **kwargs)
    except Exception as exc:
        try:
            exc._resqnet_specialist_agent = agent_name
        except Exception:
            pass
        raise


class SupervisorAgentState(TypedDict, total=False):
    request_id: int
    requested_quantities: dict[int, int]
    policy_document_id: int | None
    policy_question: str | None
    current_user_id: int
    workflow_reference: str | None
    assistance_categories: list[str]
    executed_agents: list[str]
    skipped_agents: dict[str, str]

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

        user_id = state.get("current_user_id")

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

        categories = relief_request.assistance_type if isinstance(relief_request.assistance_type, list) else [relief_request.assistance_type]
        categories = list(dict.fromkeys(str(x).strip().upper() for x in categories if x))
        return {
            "request_status": relief_request.status,
            "current_user_id": authorized_user.id,
            "assistance_categories": categories,
            "executed_agents": ["LOCATION"],
            "skipped_agents": {},
            "shelter_result": ShelterAgentResult(request_id=relief_request.id, people_count=relief_request.people_count,
                missing_information=["Agent not selected by request category"]),
            "resource_result": ResourceAgentResult(request_id=relief_request.id, people_count=relief_request.people_count,
                assistance_required=categories, missing_information=["Agent not selected by request category"]),
            "volunteer_result": VolunteerAgentResult(request_id=relief_request.id,
                assistance_required=categories, missing_information=["Agent not selected by request category"]),
        }

    def run_location_agent(state: SupervisorAgentState) -> dict:
        result = _run_specialist("LOCATION", analyze_request_location,
            db=db,
            request_id=state["request_id"],
        )

        return {"location_result": result}

    def run_shelter_agent(state: SupervisorAgentState) -> dict:
        result = _run_specialist("SHELTER", analyze_shelter_request,
            db=db,
            request_id=state["request_id"],
        )

        return {"shelter_result": result, "executed_agents": state.get("executed_agents", []) + ["SHELTER"]}

    def run_resource_agent(state: SupervisorAgentState) -> dict:
        result = _run_specialist("RESOURCE", analyze_resource_request,
            db=db,
            request_id=state["request_id"],
            requested_quantities=state.get("requested_quantities", {}),
        )

        return {"resource_result": result, "executed_agents": state.get("executed_agents", []) + ["RESOURCE"]}

    def run_volunteer_agent(state: SupervisorAgentState) -> dict:
        result = _run_specialist("VOLUNTEER", analyze_volunteer_request,
            db=db,
            request_id=state["request_id"],
        )

        return {"volunteer_result": result, "executed_agents": state.get("executed_agents", []) + ["VOLUNTEER"]}

    def run_allocation_agent(state: SupervisorAgentState) -> dict:
        result = _run_specialist("ALLOCATION", analyze_allocation_request,
            db=db,
            request_id=state["request_id"],
            requested_quantities=state.get(
                "requested_quantities",
                {},
            ),
            resource_result=state.get("resource_result"),
            shelter_result=state.get("shelter_result"),
            volunteer_result=state.get("volunteer_result"),
            workflow_reference=state.get("workflow_reference"),
        )

        return {"allocation_result": result, "executed_agents": state.get("executed_agents", []) + ["ALLOCATION"]}

    def route_resource(state: SupervisorAgentState) -> str:
        categories = set(state.get("assistance_categories", []))
        request = db.get(ReliefRequest, state["request_id"])
        requirements = request.resource_requirements if request and isinstance(request.resource_requirements, dict) else {}
        needed = bool(categories & {"FOOD", "DRINKING_WATER", "WATER", "MEDICAL_ASSISTANCE", "MEDICAL", "ESSENTIAL_MEDICINES", "CLOTHING", "SANITATION_SUPPLIES", "OTHER", "EVACUATION", "TRANSPORTATION", "TRANSPORT"} or requirements or state.get("requested_quantities"))
        return "resource" if needed else "skip_resource"

    def after_resource(state: SupervisorAgentState) -> str:
        categories = set(state.get("assistance_categories", []))
        needed = bool(categories & {"SHELTER", "TEMPORARY_SHELTER", "EVACUATION"})
        if needed:
            return "shelter"
        state.setdefault("skipped_agents", {})["SHELTER"] = "No shelter or evacuation requirement in the persisted request."
        return "skip_shelter"

    def after_location(state: SupervisorAgentState) -> str:
        if route_resource(state) == "resource":
            return "resource"
        state.setdefault("skipped_agents", {})["RESOURCE"] = "No resource category or persisted quantity requirement."
        return after_resource(state)

    def after_shelter(state: SupervisorAgentState) -> str:
        categories = set(state.get("assistance_categories", []))
        # Distribution, medical, rescue and evacuation all require a
        # qualified operational responder recommendation.
        if categories:
            return "volunteer"
        state.setdefault("skipped_agents", {})["VOLUNTEER"] = "No assistance category was persisted."
        return "skip_volunteer"

    def after_resource_skip(state: SupervisorAgentState) -> str:
        return after_resource(state)

    def after_shelter_skip(state: SupervisorAgentState) -> str:
        return after_shelter(state)

    def after_volunteer_skip(state: SupervisorAgentState) -> str:
        return "allocation"

    def route_policy(state: SupervisorAgentState) -> str:
        return "policy"

    def run_policy_agent(state: SupervisorAgentState) -> dict:
        current_user = db.get(User, state["current_user_id"])
        if current_user is None or not current_user.is_active:
            raise PermissionError("Policy access requires an active user")
        request = db.get(ReliefRequest, state["request_id"])
        categories = state.get("assistance_categories", [])
        question = state.get("policy_question") or (
            "Summarize applicable verified official policy guidance and limitations for assistance categories: "
            + ", ".join(categories)
        )
        result = _run_specialist("POLICY", analyze_policy_request,
            db=db,
            request_id=state["request_id"],
            document_id=state.get("policy_document_id"),
            question=question,
            current_user=current_user,
        )

        return {"policy_result": result, "executed_agents": state.get("executed_agents", []) + ["POLICY"]}

    def prepare_supervisor_result(
        state: SupervisorAgentState,
    ) -> dict:
        location = state["location_result"]
        request = db.get(ReliefRequest, state["request_id"])
        categories = set(state.get("assistance_categories", []))
        shelter = state.get("shelter_result") or ShelterAgentResult(request_id=state["request_id"], people_count=request.people_count, missing_information=[])
        resource = state.get("resource_result") or ResourceAgentResult(request_id=state["request_id"], people_count=request.people_count, assistance_required=sorted(categories), missing_information=[])
        volunteer = state.get("volunteer_result") or VolunteerAgentResult(request_id=state["request_id"], assistance_required=sorted(categories), missing_information=[])
        allocation = state["allocation_result"]
        policy = state.get("policy_result")
        fraud_review = db.query(FraudReview).filter_by(
            request_id=state["request_id"],
        ).one_or_none()
        if not isinstance(fraud_review, FraudReview):
            fraud_review = None

        missing = []

        for agent_result in (location, allocation):
            missing.extend(
                agent_result.missing_information
            )

        if policy is not None:
            missing.extend(
                policy.missing_information
            )

        # The policy node records its own execution in the graph state. Do not
        # infer execution from a missing result or mark a completed evidence
        # search as skipped.
        executed = list(dict.fromkeys(state.get("executed_agents", [])))
        skipped = {}
        for agent_name in ("RESOURCE", "SHELTER", "VOLUNTEER"):
            if agent_name not in executed:
                skipped[agent_name] = state.get("skipped_agents", {}).get(agent_name, "Not required by persisted request categories or quantities.")
        record_routing(executed, list(skipped))
        if policy is not None:
            allocation.policy_citations = [source.model_dump(mode="json") for source in policy.sources]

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
            fraud_review_status=fraud_review.status if fraud_review else None,
            fraud_risk_score=fraud_review.risk_score if fraud_review else None,
            fraud_reason_codes=list(fraud_review.reason_codes or []) if fraud_review else [],
            executed_agents=executed,
            skipped_agents=skipped,
            disaster_reference=allocation.disaster_reference,
            disaster_config_version=allocation.disaster_config_version,
            policy_evidence_status=("EVIDENCE_FOUND" if policy and policy.evidence_found else "INSUFFICIENT_ACTIVE_EVIDENCE"),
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
    graph.add_conditional_edges("location_agent", after_location, {
        "resource": "resource_agent", "shelter": "shelter_agent",
        "volunteer": "volunteer_agent", "allocation": "allocation_agent",
        "skip_resource": "resource_agent_skip",
        "skip_shelter": "shelter_agent_skip",
    })
    graph.add_node("resource_agent_skip", lambda state: {"skipped_agents": {**state.get("skipped_agents", {}), "RESOURCE": "No resource categories, quantities or persisted requirements."}})
    graph.add_conditional_edges("resource_agent", after_resource, {"shelter": "shelter_agent", "skip_shelter": "shelter_agent_skip"})
    graph.add_node("shelter_agent_skip", lambda state: {"skipped_agents": {**state.get("skipped_agents", {}), "SHELTER": "No shelter or evacuation requirement in the persisted request."}})
    graph.add_conditional_edges("resource_agent_skip", after_resource_skip, {"shelter": "shelter_agent", "skip_shelter": "shelter_agent_skip", "volunteer": "volunteer_agent", "allocation": "allocation_agent"})
    graph.add_conditional_edges("shelter_agent", after_shelter, {"volunteer": "volunteer_agent", "skip_volunteer": "volunteer_agent_skip"})
    graph.add_conditional_edges("shelter_agent_skip", after_shelter_skip, {"volunteer": "volunteer_agent", "skip_volunteer": "volunteer_agent_skip"})
    graph.add_conditional_edges("volunteer_agent", lambda state: "allocation", {"allocation": "allocation_agent"})
    graph.add_conditional_edges("volunteer_agent_skip", after_volunteer_skip, {"allocation": "allocation_agent"})
    graph.add_node("volunteer_agent_skip", lambda state: {"skipped_agents": {**state.get("skipped_agents", {}), "VOLUNTEER": "No relevant persisted assistance categories."}})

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


@traced("agent.supervisor")
def analyze_supervisor_request(
    db: Session,
    request_id: int,
    current_user: User,
    requested_quantities: dict[int, int] | None = None,
    policy_document_id: int | None = None,
    policy_question: str | None = None,
    workflow_reference: str | None = None,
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

    safe_policy_question = policy_question
    if policy_question is not None:
        request = db.get(ReliefRequest, request_id)
        citizen = db.get(Citizen, request.citizen_id) if request else None
        citizen_user = db.get(User, citizen.user_id) if citizen else None
        private_values = [
            request.location if request else None,
            request.contact_phone if request else None,
            citizen.address if citizen else None,
            citizen.emergency_contact if citizen else None,
            citizen_user.phone if citizen_user else None,
            citizen_user.email if citizen_user else None,
        ]
        safe_policy_question = redact_sensitive_query(
            policy_question, [value for value in private_values if value],
        )

    graph = build_supervisor_graph(db)

    trace_context = nullcontext()
    try:
        from langchain_core.tracers.context import tracing_context
        trace_context = tracing_context(enabled=False)
    except ImportError:
        pass
    with trace_context, trace_operation("workflow.supervisor"):
        final_state = graph.invoke({
        "request_id": validated_input.request_id,
        "requested_quantities": (
            validated_input.requested_quantities
        ),
        "policy_document_id": (
            validated_input.policy_document_id
        ),
        "policy_question": (
            safe_policy_question
        ),
        # LangGraph traces retain only the authenticated numeric actor ID,
        # never the ORM User object or credentials/contact fields.
        "current_user_id": current_user.id,
        "workflow_reference": workflow_reference,
    })

    return SupervisorAgentResult.model_validate(
        final_state["result"]
    )
