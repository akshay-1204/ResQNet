"""Deterministic, read-only assembly and validation of allocation proposals."""
from typing import Any, TypedDict
from langgraph.graph import StateGraph, START, END
from sqlalchemy.orm import Session

from app.models.models import DisasterEvent, ReliefRequest
from app.ai.agents.shelter_agent import analyze_shelter_request
from app.ai.agents.resource_agent import analyze_resource_request, persisted_requirement_unit
from app.ai.agents.volunteer_agent import analyze_volunteer_request
from app.schemas.allocation_agent import (
    AllocationAgentResult, AllocationResourceRecommendation,
    AllocationShelterRecommendation, AllocationVolunteerRecommendation,
)
from app.schemas.shelter_agent import ShelterAgentResult
from app.schemas.resource_agent import ResourceAgentResult
from app.schemas.volunteer_agent import VolunteerAgentResult
from app.core.safe_tracing import traced


class AllocationAgentState(TypedDict, total=False):
    request_id: int
    requested_quantities: dict[int, int]
    workflow_reference: str | None
    resource_result: ResourceAgentResult
    shelter_result: ShelterAgentResult
    volunteer_result: VolunteerAgentResult
    result: AllocationAgentResult


def build_allocation_graph(db: Session):
    """Compile the allocation assembly node for direct agent callers."""
    graph = StateGraph(AllocationAgentState)
    graph.add_node("validate_and_publish_proposal", lambda state: {
        "result": analyze_allocation_request(
            db, state["request_id"], state.get("requested_quantities"),
            resource_result=state.get("resource_result"),
            shelter_result=state.get("shelter_result"),
            volunteer_result=state.get("volunteer_result"),
            workflow_reference=state.get("workflow_reference"),
        )
    })
    graph.add_edge(START, "validate_and_publish_proposal")
    graph.add_edge("validate_and_publish_proposal", END)
    return graph.compile()


def _categories(request: ReliefRequest) -> set[str]:
    values = request.assistance_type if isinstance(request.assistance_type, list) else [request.assistance_type]
    return {str(value).strip().upper() for value in values if value}


@traced("agent.allocation")
def analyze_allocation_request(
    db: Session,
    request_id: int,
    requested_quantities: dict[int, int] | None = None,
    *,
    resource_result: ResourceAgentResult | None = None,
    shelter_result: ShelterAgentResult | None = None,
    volunteer_result: VolunteerAgentResult | None = None,
    workflow_reference: str | None = None,
) -> AllocationAgentResult:
    quantities = requested_quantities or {}
    if any(type(i) is not int or i <= 0 or type(q) is not int or q <= 0 for i, q in quantities.items()):
        raise ValueError("Inventory IDs and requested quantities must be positive integers")
    request = db.get(ReliefRequest, request_id)
    if request is None:
        raise ValueError("Relief request not found")
    if type(request.people_count) is not int or request.people_count <= 0:
        raise ValueError("Invalid people_count")
    disaster = db.get(DisasterEvent, request.disaster_id)
    if disaster is None:
        raise ValueError("Disaster not found")

    categories = _categories(request)
    needs_shelter = bool(categories & {"SHELTER", "TEMPORARY_SHELTER", "EVACUATION"})
    needs_volunteer = bool(categories)
    needs_resources = bool(categories & {"FOOD", "DRINKING_WATER", "WATER", "MEDICAL_ASSISTANCE", "MEDICAL", "ESSENTIAL_MEDICINES", "CLOTHING", "SANITATION_SUPPLIES", "OTHER", "EVACUATION", "TRANSPORTATION", "TRANSPORT"}) or bool(request.resource_requirements) or bool(quantities)
    if resource_result is None and needs_resources:
        resource_result = analyze_resource_request(db, request_id, quantities)
    if shelter_result is None and needs_shelter:
        shelter_result = analyze_shelter_request(db, request_id)
    if volunteer_result is None and needs_volunteer:
        volunteer_result = analyze_volunteer_request(db, request_id)

    missing: list[str] = []
    selected_shelter = None
    shelter_candidates = shelter_result.recommended_shelters if shelter_result else []
    for candidate in shelter_candidates if needs_shelter else []:
        if candidate.can_accommodate:
            selected_shelter = AllocationShelterRecommendation(
                shelter_id=candidate.shelter_id, shelter_name=candidate.name,
                total_capacity=candidate.total_capacity or candidate.available_capacity + (candidate.current_occupancy or 0) + candidate.reserved_occupancy,
                current_occupancy=candidate.current_occupancy or 0,
                required_spaces=request.people_count,
                available_capacity_snapshot=candidate.available_capacity,
                accessibility=candidate.accessibility, facilities=candidate.facilities,
                reason=candidate.reason,
            )
            break
    if needs_shelter and selected_shelter is None:
        missing.append("shelter_with_sufficient_verified_capacity")
    elif not needs_shelter:
        missing.append("shelter_agent_skipped:not_required_for_assistance_category")

    volunteer_candidate = volunteer_result.recommended_volunteers[0] if volunteer_result and volunteer_result.recommended_volunteers else None
    selected_volunteer = None
    if volunteer_candidate and volunteer_candidate.available_capacity > 0:
        selected_volunteer = AllocationVolunteerRecommendation(
            volunteer_id=volunteer_candidate.volunteer_id,
            verification_status="VERIFIED", availability_status="AVAILABLE",
            public_reference_id=volunteer_candidate.public_reference_id,
            active_assignments=volunteer_candidate.active_assignments,
            available_capacity=volunteer_candidate.available_capacity,
            reason=volunteer_candidate.reason,
        )
    if needs_volunteer and selected_volunteer is None:
        missing.append("matching_verified_disaster_available_volunteer")
    elif not needs_volunteer:
        missing.append("volunteer_agent_skipped:not_required_for_assistance_category")

    resource_candidates = {item.inventory_id: item for item in resource_result.recommended_resources} if resource_result else {}
    requirements = request.resource_requirements if isinstance(request.resource_requirements, dict) else {}
    requested: dict[int, int] = dict(quantities)
    category_shortages: list[dict[str, Any]] = []
    # Translate persisted resource-name requirements to actual offer-qualified
    # inventory references without inventing inventory or silently dropping quantity.
    for name, quantity in requirements.items():
        if type(quantity) is not int or quantity <= 0:
            continue
        remaining = quantity
        category = str(name).strip().upper()
        candidates = [
            c for c in resource_candidates.values()
            if category.casefold() in {c.resource_name.casefold(), c.category.casefold()}
            or (category in {"WATER", "DRINKING_WATER"}
                and c.category.strip().upper() in {"WATER", "DRINKING_WATER"})
        ]
        eligible_available = sum(c.available_quantity for c in candidates)
        for candidate in candidates:
            if candidate.inventory_id in requested:
                continue
            proposed_from_candidate = min(remaining, candidate.available_quantity)
            # Allocation recommendation quantities are strictly positive. A
            # zero-stock match is represented as a category shortage below,
            # never as a zero-quantity resource proposal.
            if proposed_from_candidate <= 0:
                continue
            requested[candidate.inventory_id] = proposed_from_candidate
            remaining -= proposed_from_candidate
            if remaining <= 0:
                break
        if remaining > 0:
            missing.append(f"quantity_mapping_unfulfilled:{name}:{remaining}")
            category_shortages.append({
                "category": category,
                "requested_quantity": quantity,
                "proposed_quantity": quantity - remaining,
                "available_quantity": eligible_available,
                "shortage_quantity": remaining,
                "unit": persisted_requirement_unit(request, category, quantity),
                "status": "UNAVAILABLE" if eligible_available == 0 else "INSUFFICIENT_RESOURCES",
                "reason": (
                    "No eligible disaster-specific inventory is available."
                    if eligible_available == 0 else
                    "Eligible available inventory is below the persisted request quantity."
                ),
            })
    resources = []
    unfulfilled: list[dict[str, Any]] = list(category_shortages)
    for inventory_id, wanted in requested.items():
        candidate = resource_candidates.get(inventory_id)
        if candidate is None:
            unfulfilled.append({"inventory_id": inventory_id, "requested_quantity": wanted,
                                "proposed_quantity": 0, "shortage_quantity": wanted,
                                "reason": "No currently eligible disaster-specific offer references this inventory."})
            continue
        proposed = min(wanted, candidate.available_quantity)
        shortage = wanted - proposed
        resources.append(AllocationResourceRecommendation(
            inventory_id=inventory_id, resource_id=candidate.resource_id,
            resource_name=candidate.resource_name, requested_quantity=wanted,
            proposed_quantity=proposed, available_quantity=candidate.available_quantity,
            shortage_quantity=shortage, availability_snapshot={
                "available": candidate.available_quantity, "reserved": candidate.reserved_quantity,
                "dispatched": candidate.dispatched_quantity, "damaged": candidate.damaged_quantity,
                "offer_id": candidate.offer_id, "checked_at": candidate.availability_checked_at,
            }, unit=candidate.unit,
            reason=candidate.reason + (f" Requested {wanted}; proposal can supply {proposed}; shortage {shortage}." if shortage else ""),
        ))
        if shortage:
            unfulfilled.append({"inventory_id": inventory_id, "requested_quantity": wanted,
                                "proposed_quantity": proposed, "shortage_quantity": shortage,
                                "unit": candidate.unit, "reason": "Offer-qualified available stock is below requested quantity."})
    if needs_resources and not requested:
        missing.append("explicit_resource_quantities_required")
    if not needs_resources:
        missing.append("resource_agent_skipped:not_required_for_assistance_category")

    requested_assistance = []
    for category in sorted(categories):
        quantity = next((value for name, value in requirements.items()
                         if isinstance(name, str) and name.strip().upper() == category
                         and type(value) is int and value > 0), None)
        requested_assistance.append({
            "category": category,
            "requested_quantity": quantity,
            "unit": persisted_requirement_unit(request, category, quantity) if quantity is not None else None,
        })
    proposed_assistance = [{"inventory_id": item.inventory_id, "resource_id": item.resource_id,
        "resource_name": item.resource_name, "requested_quantity": item.requested_quantity,
        "proposed_quantity": item.proposed_quantity, "unit": item.unit} for item in resources]
    if selected_shelter:
        proposed_assistance.append({"category": "SHELTER", "shelter_id": selected_shelter.shelter_id,
                                    "proposed_quantity": selected_shelter.required_spaces, "unit": "person_spaces"})
    vehicles = resource_result.vehicle_candidates if resource_result else []
    ngos = resource_result.ngo_candidates if resource_result else []
    reasons = [item.reason for item in resources]
    if selected_shelter:
        reasons.append(selected_shelter.reason)
    if selected_volunteer:
        reasons.append(selected_volunteer.reason)
    limitations = list(dict.fromkeys(
        [lim for item in resource_result.recommended_resources for lim in item.limitations] if resource_result else []
    ))
    result = AllocationAgentResult(
        request_id=request.id, people_count=request.people_count, request_status=request.status,
        shelter=selected_shelter, volunteer=selected_volunteer, resources=resources,
        workflow_reference=workflow_reference, request_reference=request.public_reference_id,
        disaster_reference=disaster.public_reference_id,
        disaster_config_version=disaster.zone_config_version, geographic_zone=request.location_zone,
        deterministic_priority=request.priority, requested_assistance=requested_assistance,
        proposed_assistance=proposed_assistance, unfulfilled_requirements=unfulfilled,
        vehicle_recommendations=vehicles, ngo_recommendations=ngos,
        availability_snapshots={"resource_candidates": [r.availability_snapshot for r in resources],
                                 "shelter": {"available_capacity": selected_shelter.available_capacity_snapshot} if selected_shelter else {}},
        matching_reasons=reasons, relevant_limitations=limitations,
        missing_information=list(dict.fromkeys(missing)),
        partial_fulfillment=any(item.proposed_quantity > 0 for item in resources),
        fulfillment_status=(
            "UNAVAILABLE" if (requirements or requested) and not any(item.available_quantity > 0 for item in resources)
            else "PARTIAL" if category_shortages or any(item.shortage_quantity for item in resources)
            else "FULL" if requirements or requested
            else "NOT_QUANTIFIED"
        ),
        recommendation_summary=("Read-only proposal using current Batch 7 eligibility and availability checks. "
            "Requested and proposed quantities are shown separately; any gap is explicit. Human approval and live revalidation are required."),
        requires_human_approval=True, allocation_created=False, inventory_reserved=False,
        shelter_occupancy_updated=False,
    )
    return AllocationAgentResult.model_validate(result)
