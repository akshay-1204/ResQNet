"""Read-only resource recommendations backed by Batch 7 matching rules."""
from typing import TypedDict
import re

from langgraph.graph import StateGraph, START, END
from sqlalchemy.orm import Session

from app.models.models import ReliefRequest
from app.schemas.resource_agent import ResourceRecommendation, ResourceAgentResult
from app.services.relief_operations import match_resources
from app.core.safe_tracing import traced


_FOOD_PACKET_UNIT = re.compile(r"^\s*(\d+)\s+food\s+packets?\s*$", re.IGNORECASE)


def persisted_requirement_unit(request: ReliefRequest, category: str, quantity: int) -> str | None:
    """Return a unit only when a persisted, same-quantity structured note states it."""
    if category.strip().upper() != "FOOD":
        return None
    for item in request.urgent_requirements or []:
        if not isinstance(item, str):
            continue
        match = _FOOD_PACKET_UNIT.fullmatch(item)
        if match and int(match.group(1)) == quantity:
            return "packets"
    return None


class ResourceAgentState(TypedDict, total=False):
    request_id: int
    requested_quantities: dict[int, int]
    request: ReliefRequest
    recommendations: list[dict]
    result: ResourceAgentResult


def build_resource_graph(db: Session):
    def load_request(state: ResourceAgentState) -> dict:
        request_id = state["request_id"]
        if type(request_id) is not int or request_id <= 0:
            raise ValueError("request_id must be positive")
        request = db.get(ReliefRequest, request_id)
        if request is None:
            raise ValueError("Relief request not found")
        if type(request.people_count) is not int or request.people_count <= 0:
            raise ValueError("Relief request must have a positive people_count")
        if not isinstance(request.assistance_type, list) or any(
            not isinstance(value, str) or not value.strip()
            for value in request.assistance_type
        ):
            raise ValueError("Relief request assistance_type must be a list of non-empty strings")
        return {"request": request}

    def query_authoritative_matches(state: ResourceAgentState) -> dict:
        # Reuse the same offer, NGO, lifecycle, geography, expiry, stock,
        # vehicle commitment and responder eligibility rules as Batch 7.
        result = match_resources(db, state["request"], limit=100)
        return {"recommendations": result["candidates"], "matching_result": result}

    def prepare_result(state: ResourceAgentState) -> dict:
        request = state["request"]
        raw = state.get("matching_result", {})
        candidates = state.get("recommendations", [])
        quantities = state.get("requested_quantities", {})
        inventory = [item for item in candidates if item.get("kind") == "INVENTORY"]
        recommendations = []
        matched = set()
        for item in inventory:
            inv_id = item.get("inventory_id")
            requested = quantities.get(inv_id) if isinstance(quantities, dict) else None
            available = int(item.get("available_quantity", 0))
            shortage = max(0, requested - available) if type(requested) is int else None
            matched.add(inv_id)
            recommendations.append(ResourceRecommendation(
                resource_id=item["resource_id"], resource_name=item["resource"],
                category=str(item.get("category", item["resource"])).upper(), unit=item["unit"],
                organization_id=item["organization_id"], inventory_id=inv_id,
                offer_id=item.get("offer_id"), available_quantity=available,
                reserved_quantity=int(item.get("reserved_quantity", 0)),
                dispatched_quantity=int(item.get("dispatched_quantity", 0)),
                damaged_quantity=int(item.get("damaged_quantity", 0)),
                requested_quantity=requested, shortage_quantity=shortage,
                can_fulfill=(requested <= available if type(requested) is int else None),
                reason="; ".join(item.get("reasons", [])) or "Eligible disaster-specific offer",
                limitations=item.get("limitations", []),
                availability_checked_at=item.get("availability_checked_at"),
            ))
        missing = []
        shortages = list(raw.get("shortages", []))
        if not quantities:
            missing.append("requested_quantities")
        if not inventory:
            missing.append("eligible_disaster_resource_offers")
        # A requested consumable category with no eligible disaster offer is
        # an explicit shortage signal, even when the citizen did not quantify
        # the amount. Do not infer a requested quantity or invent stock.
        categories = {
            str(value).strip().upper()
            for value in (request.assistance_type if isinstance(request.assistance_type, list)
                          else [request.assistance_type])
            if value
        }
        non_inventory_categories = {
            "SHELTER", "TEMPORARY_SHELTER", "EMERGENCY_RESCUE", "RESCUE",
            "EVACUATION", "TRANSPORT", "TRANSPORTATION", "VOLUNTEER",
        }
        offered_categories = {item.category.strip().upper() for item in recommendations}
        requirements_by_category = {
            str(name).strip().upper(): quantity
            for name, quantity in (request.resource_requirements or {}).items()
            if isinstance(name, str) and type(quantity) is int and quantity > 0
        }
        for category in sorted(categories - non_inventory_categories):
            matching = any(
                category == offered or
                (category in {"WATER", "DRINKING_WATER"} and offered in {"WATER", "DRINKING_WATER"})
                for offered in offered_categories
            )
            if not matching:
                requested_quantity = requirements_by_category.get(category)
                unit = (persisted_requirement_unit(request, category, requested_quantity)
                        if requested_quantity is not None else None)
                missing.append(f"inventory_for_{category.lower()}")
                shortages.append({
                    "category": category,
                    "status": "UNAVAILABLE",
                    "available_quantity": 0,
                    "requested_quantity": requested_quantity,
                    "shortage_quantity": requested_quantity,
                    "unit": unit,
                    "reason": "No eligible, active, area-matched disaster inventory offer was found.",
                })
        for inv_id in quantities if isinstance(quantities, dict) else []:
            if inv_id not in matched:
                missing.append(f"inventory_{inv_id}_not_an_eligible_offer")
        insufficient = any(
            type(item.get("shortage")) in (int, float) and item["shortage"] > 0
            for item in shortages if isinstance(item, dict)
        ) or any(item.shortage_quantity for item in recommendations) or bool(
            any(item.get("status") == "UNAVAILABLE" for item in shortages if isinstance(item, dict))
        )
        result = ResourceAgentResult(
            request_id=request.id, people_count=request.people_count,
            assistance_required=[str(x).upper() for x in (request.assistance_type if isinstance(request.assistance_type, list) else [request.assistance_type]) if x],
            recommended_resources=recommendations, missing_information=missing,
            insufficient_resources=insufficient,
            shortages=shortages,
            vehicle_candidates=[item for item in candidates if item.get("kind") == "VEHICLE"],
            ngo_candidates=[item for item in candidates if item.get("kind") in {"NGO_VOLUNTEER_CAPACITY", "INVENTORY"}],
        )
        return {"result": result}

    graph = StateGraph(ResourceAgentState)
    graph.add_node("load_request", load_request)
    graph.add_node("query_authoritative_matches", query_authoritative_matches)
    graph.add_node("prepare_result", prepare_result)
    graph.add_edge(START, "load_request")
    graph.add_edge("load_request", "query_authoritative_matches")
    graph.add_edge("query_authoritative_matches", "prepare_result")
    graph.add_edge("prepare_result", END)
    return graph.compile()


@traced("agent.resource")
def analyze_resource_request(db: Session, request_id: int, requested_quantities: dict[int, int] | None = None) -> ResourceAgentResult:
    if requested_quantities is not None and any(
        type(key) is not int or key <= 0 or type(value) is not int or value <= 0
        for key, value in requested_quantities.items()
    ):
        raise ValueError("Requested inventory quantities must be positive integers")
    state = build_resource_graph(db).invoke({"request_id": request_id, "requested_quantities": requested_quantities or {}})
    return ResourceAgentResult.model_validate(state["result"])
