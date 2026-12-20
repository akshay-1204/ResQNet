"""Authoritative volunteer, NGO, inventory and responder matching rules."""
from __future__ import annotations

from datetime import datetime, timezone
from math import isfinite
import re

from sqlalchemy.orm import Session

from app.models.models import (
    Allocation, Assignment, DisasterEvent, DisasterSupportOffer, IdentityVerification,
    Inventory, Organization, OrganizationApplicant, ReliefRequest, Resource,
    Shelter, User, Vehicle, Volunteer, VolunteerDisasterAvailability,
)
from app.services.disaster_operations import allows_support_offers
from app.services.geospatial import haversine_distance_km
from app.services.phone_verification import organization_phone_proofs, phone_verification


def volunteer_operational_eligibility_blockers(
    db: Session,
    volunteer: Volunteer | None,
    *,
    allow_on_duty: bool = False,
    require_global_availability: bool = True,
) -> list[str]:
    """Return safe, stable reason codes explaining volunteer eligibility gaps."""
    if volunteer is None:
        return ["VOLUNTEER_PROFILE_MISSING"]
    user = db.get(User, volunteer.user_id)
    latest = (db.query(IdentityVerification).filter(IdentityVerification.user_id == volunteer.user_id)
              .order_by(IdentityVerification.submitted_at.desc(), IdentityVerification.id.desc()).first())
    blockers: list[str] = []
    if user is None or not user.is_active:
        blockers.append("ACCOUNT_NOT_ACTIVE")
    elif not phone_verification(db, user).is_genuine:
        blockers.append("GENUINE_PHONE_VERIFICATION_REQUIRED")
    if volunteer.verification_status != "VERIFIED":
        blockers.append("ADMINISTRATOR_PROFILE_APPROVAL_REQUIRED")
    if volunteer.identity_verification_status != "VERIFIED":
        blockers.append("IDENTITY_REVIEW_REQUIRED")
    if volunteer.operational_readiness_status != "READY":
        blockers.append("PROFILE_NOT_READY")
    if latest is None or latest.status != "VERIFIED" or latest.is_mock:
        blockers.append("GENUINE_IDENTITY_REVIEW_REQUIRED")
    if require_global_availability and volunteer.availability_status not in ({"AVAILABLE", "ON_DUTY"} if allow_on_duty else {"AVAILABLE"}):
        blockers.append("OVERALL_AVAILABILITY_REQUIRED")
    return blockers


def volunteer_operationally_eligible(
    db: Session,
    volunteer: Volunteer,
    *,
    allow_on_duty: bool = False,
    require_global_availability: bool = True,
) -> bool:
    return not volunteer_operational_eligibility_blockers(
        db, volunteer, allow_on_duty=allow_on_duty,
        require_global_availability=require_global_availability,
    )


def organization_operational_eligibility_blockers(
    db: Session, organization: Organization | None,
) -> list[str]:
    """Return allowlisted reasons an organization cannot perform operations."""
    if organization is None:
        return ["ORGANIZATION_PROFILE_MISSING"]
    blockers: list[str] = []
    if organization.verification_status != "VERIFIED":
        blockers.append("ORGANIZATION_ADMIN_APPROVAL_REQUIRED")
    if organization.identity_verification_status != "VERIFIED":
        blockers.append("ORGANIZATION_IDENTITY_REVIEW_REQUIRED")
    if organization.registration_verification_status != "VERIFIED":
        blockers.append("ORGANIZATION_REGISTRATION_REVIEW_REQUIRED")

    representative, representative_phone, contact_phone = organization_phone_proofs(db, organization)
    if representative is None or not representative.is_active:
        blockers.append("ORGANIZATION_REPRESENTATIVE_INACTIVE")
    if not representative_phone.is_genuine:
        blockers.append("ORGANIZATION_REPRESENTATIVE_PHONE_REQUIRED")
    if not contact_phone.is_genuine:
        blockers.append("ORGANIZATION_CONTACT_PHONE_REQUIRED")
    latest_identity = (
        db.query(IdentityVerification)
        .filter(IdentityVerification.user_id == (representative.id if representative else -1))
        .order_by(IdentityVerification.submitted_at.desc(), IdentityVerification.id.desc())
        .first()
    )
    if latest_identity is None or latest_identity.status != "VERIFIED" or latest_identity.is_mock:
        blockers.append("ORGANIZATION_GENUINE_REPRESENTATIVE_IDENTITY_REQUIRED")
    return blockers


def organization_operationally_eligible(db: Session, organization: Organization | None) -> bool:
    return not organization_operational_eligibility_blockers(db, organization)


def organization_for_user(db: Session, user_id: int, *, verified: bool = False) -> Organization | None:
    applicant = db.get(OrganizationApplicant, user_id)
    organization = db.get(Organization, applicant.organization_id) if applicant else None
    if not organization:
        return None
    if verified and not organization_operationally_eligible(db, organization):
        return None
    return organization


def area_matches(candidate_areas, request: ReliefRequest) -> bool:
    """Conservative administrative-area intersection; never claims GPS proximity."""
    fields = ("state", "district", "city", "mandal", "village", "ward", "locality", "postal_code")
    values = {field: " ".join(str(getattr(request, field) or "").casefold().split()) for field in fields}
    for candidate in candidate_areas or []:
        if isinstance(candidate, str):
            if candidate and candidate.casefold() in {values[f] for f in fields if values[f]}:
                return True
        elif isinstance(candidate, dict):
            normalized = {str(k).casefold(): " ".join(str(v).casefold().split()) for k, v in candidate.items()}
            # The Volunteer availability form stores its locality as
            # {"area": "..."}. Treat that label as an exact match against the
            # persisted administrative fields, while retaining conservative
            # equality checks and never inferring geographic proximity.
            area_label = normalized.get("area")
            if area_label and area_label in {value for value in values.values() if value}:
                return True
            comparable = [f for f in fields if normalized.get(f) and values[f]]
            if comparable and all(normalized[f] == values[f] for f in comparable):
                return True
    return False


def _normalize_skill(value: object) -> str:
    """Normalize display labels to the canonical skill tokens used for matching."""
    return re.sub(r"[^A-Z0-9]+", "_", str(value).strip().upper()).strip("_")


def _safe_distance(latitude, longitude, request: ReliefRequest) -> float | None:
    if latitude is None or longitude is None or request.latitude is None or request.longitude is None or not request.location_confirmed:
        return None
    try:
        value = haversine_distance_km(latitude, longitude, request.latitude, request.longitude)
        return value if isfinite(value) else None
    except (TypeError, ValueError):
        return None


def match_resources(db: Session, request: ReliefRequest, *, limit: int = 20) -> dict:
    """Explainable candidates only; not an authorization or dispatch decision."""
    disaster = db.get(DisasterEvent, request.disaster_id)
    if not disaster:
        return {"request_reference": request.public_reference_id, "candidates": [], "shortages": ["DISASTER_NOT_FOUND"]}
    if not allows_support_offers(disaster):
        return {"request_reference": request.public_reference_id, "disaster_reference": disaster.public_reference_id,
                "category": request.assistance_type, "priority": request.priority, "zone": request.location_zone,
                "candidates": [], "shortages": ["DISASTER_NOT_ACCEPTING_NEW_SUPPORT"], "recommendation_only": True}
    now = datetime.now(timezone.utc)
    category_values = request.assistance_type if isinstance(request.assistance_type, list) else [request.assistance_type]
    categories = {str(x).upper() for x in category_values}
    requirements = request.resource_requirements if isinstance(request.resource_requirements, dict) else {}
    resource_terms = categories | {str(key).upper() for key in requirements}
    candidates: list[dict] = []
    shortages: list[dict] = []

    availability_rows = db.query(VolunteerDisasterAvailability).filter(
        VolunteerDisasterAvailability.disaster_id == disaster.id,
        VolunteerDisasterAvailability.status == "AVAILABLE",
    ).all()
    seen_volunteers = set()
    for declaration in availability_rows:
        volunteer = db.get(Volunteer, declaration.volunteer_id)
        if not volunteer or volunteer.id in seen_volunteers or not volunteer_operationally_eligible(db, volunteer):
            continue
        if declaration.available_from and declaration.available_from > now:
            continue
        if declaration.available_until and declaration.available_until <= now:
            continue
        active_count = db.query(Assignment.id).filter(
            Assignment.volunteer_id == volunteer.id,
            Assignment.status.in_(["ASSIGNED", "ACCEPTED", "IN_PROGRESS", "PARTIALLY_COMPLETED"]),
        ).count()
        if active_count >= declaration.capacity or active_count >= volunteer.max_assignment_capacity:
            continue
        declared_skills = declaration.skills or []
        if isinstance(declared_skills, dict):
            skill_list = [_normalize_skill(key) for key, enabled in declared_skills.items() if enabled is True]
        elif isinstance(declared_skills, list):
            skill_list = [_normalize_skill(x) for x in declared_skills if isinstance(x, str)]
        else:
            skill_list = []
        profile_skills = volunteer.skills or []
        if isinstance(profile_skills, str):
            profile_skills = [profile_skills]
        elif isinstance(profile_skills, dict):
            profile_skills = [key for key, enabled in profile_skills.items() if enabled is True]
        if isinstance(profile_skills, list):
            skill_list.extend(_normalize_skill(x) for x in profile_skills if isinstance(x, str))
        skill_set = set(skill_list)
        category_skills = {"FOOD": {"FOOD_DISTRIBUTION", "LOGISTICS"},
            "DRINKING_WATER": {"WATER_DISTRIBUTION", "LOGISTICS"},
            "MEDICAL_ASSISTANCE": {"MEDICAL_ASSISTANCE", "FIRST_AID"},
            "EMERGENCY_RESCUE": {"EMERGENCY_RESCUE", "RESCUE"},
            "EVACUATION": {"EVACUATION", "TRANSPORTATION"}}
        relevant = set().union(*(category_skills.get(item, {item}) for item in categories)) if categories else set()
        reasons = ["VERIFIED_AND_OPERATIONALLY_READY", "DISASTER_SPECIFIC_AVAILABILITY"]
        if relevant and not (skill_set & relevant or "LOGISTICS" in skill_set):
            continue
        if relevant:
            reasons.append("RELEVANT_SELF_DECLARED_SKILL_REQUIRES_ASSIGNMENT_VALIDATION")
        distance = _safe_distance(declaration.confirmed_latitude, declaration.confirmed_longitude, request)
        area = area_matches([declaration.operational_area, volunteer.operational_areas], request)
        if distance is None and not area:
            continue
        reasons.append("ADMIN_AREA_MATCH_NO_COORDINATES" if distance is None else "DISTANCE_FROM_CONFIRMED_INCIDENT")
        candidates.append({"kind": "VOLUNTEER", "volunteer_id": volunteer.id, "user_id": volunteer.user_id,
                           "organization_id": volunteer.organization_id, "reference": volunteer.public_reference_id,
                           "available_capacity": max(0, min(declaration.capacity, volunteer.max_assignment_capacity) - active_count),
                           "distance_km": round(distance, 2) if distance is not None else None,
                           "location_uncertain": distance is None,
                           "skills": sorted(skill_set), "matched_skills": sorted(skill_set & relevant) if categories else [],
                           "active_assignments": active_count,
                           "_sort_distance": distance,
                           "reasons": reasons, "limitations": ["Distance is not road travel time or a safety assessment."]})
        seen_volunteers.add(volunteer.id)

    offers = db.query(DisasterSupportOffer, Inventory, Resource, Organization).join(
        Inventory, Inventory.id == DisasterSupportOffer.inventory_id
    ).join(Resource, Resource.id == DisasterSupportOffer.resource_id).join(
        Organization, Organization.id == DisasterSupportOffer.organization_id
    ).filter(
        DisasterSupportOffer.disaster_id == disaster.id,
        DisasterSupportOffer.offer_type == "INVENTORY",
        DisasterSupportOffer.status.in_(["OFFERED", "ACTIVE"]),
        Inventory.available_quantity > 0,
    ).all()
    remaining_inventory: dict[int, int] = {}
    for offer, inventory, resource, organization in offers:
        if not organization_operationally_eligible(db, organization):
            continue
        if offer.available_from and offer.available_from > now or offer.available_until and offer.available_until <= now:
            continue
        if not area_matches([offer.operational_area], request):
            continue
        if resource_terms and resource.category.upper() not in resource_terms and resource.resource_name.upper() not in resource_terms:
            continue
        if inventory.expires_at and inventory.expires_at <= now:
            continue
        available = remaining_inventory.setdefault(inventory.id, inventory.available_quantity)
        candidate_quantity = min(available, offer.quantity)
        if candidate_quantity <= 0:
            continue
        remaining_inventory[inventory.id] = available - candidate_quantity
        candidates.append({"kind": "INVENTORY", "inventory_id": inventory.id, "resource_id": resource.id,
                           "organization_id": organization.id, "organization_reference": organization.public_reference_id,
                           "resource": resource.resource_name, "category": resource.category, "unit": resource.unit,
                           "available_quantity": candidate_quantity,
                           "inventory_available_quantity": inventory.available_quantity,
                           "reserved_quantity": inventory.reserved_quantity,
                           "dispatched_quantity": inventory.dispatched_quantity,
                           "damaged_quantity": inventory.damaged_quantity,
                           "expires_at": inventory.expires_at.isoformat() if inventory.expires_at else None,
                           "offer_id": offer.id,
                           "availability_checked_at": now.isoformat(), "reasons": ["VERIFIED_NGO", "ACTIVE_DISASTER_OFFER", "UNEXPIRED_STOCK"],
                           "limitations": []})

    for vehicle in db.query(Vehicle).filter(Vehicle.availability_status == "AVAILABLE",
            Vehicle.operational_status == "OPERATIONAL", Vehicle.verification_status == "VERIFIED").all():
        owner_ok = False
        if vehicle.organization_id:
            owner = db.get(Organization, vehicle.organization_id)
            owner_ok = organization_operationally_eligible(db, owner)
            offer = db.query(DisasterSupportOffer).filter(
                DisasterSupportOffer.disaster_id == disaster.id,
                DisasterSupportOffer.organization_id == vehicle.organization_id,
                DisasterSupportOffer.vehicle_id == vehicle.id,
                DisasterSupportOffer.offer_type == "VEHICLE",
                DisasterSupportOffer.status.in_(["OFFERED", "ACTIVE"]),
            ).first()
            owner_ok = owner_ok and offer is not None and (offer.available_from is None or offer.available_from <= now) and (offer.available_until is None or offer.available_until > now)
        if vehicle.volunteer_id:
            owner = db.get(Volunteer, vehicle.volunteer_id)
            declaration = db.query(VolunteerDisasterAvailability.id).filter_by(disaster_id=disaster.id,
                volunteer_id=vehicle.volunteer_id, status="AVAILABLE").first()
            owner_ok = bool(owner and volunteer_operationally_eligible(db, owner) and declaration)
        if not owner_ok or (vehicle.is_ambulance and not vehicle.ambulance_verified):
            continue
        if "EVACUATION" in categories and vehicle.seating_capacity < request.people_count:
            continue
        if "MEDICAL_ASSISTANCE" in categories and vehicle.is_ambulance and not vehicle.ambulance_verified:
            continue
        if db.query(Allocation.id).filter(Allocation.status.in_(["APPROVED", "DISPATCHED", "IN_PROGRESS"]),
                Allocation.allocation_details["vehicle_id"].as_string() == str(vehicle.id)).first():
            continue
        distance = _safe_distance(vehicle.latitude, vehicle.longitude, request)
        area = area_matches(vehicle.operational_areas, request)
        if distance is None and not area:
            continue
        transport_needed = bool(categories & {"EVACUATION", "TRANSPORTATION", "TRANSPORT", "MEDICAL_ASSISTANCE", "MEDICAL"})
        if not transport_needed:
            continue
        if categories & {"MEDICAL_ASSISTANCE", "MEDICAL"} and not vehicle.ambulance_verified:
            continue
        candidates.append({"kind": "VEHICLE", "vehicle_id": vehicle.id, "organization_id": vehicle.organization_id,
            "volunteer_id": vehicle.volunteer_id, "vehicle_type": vehicle.vehicle_type,
            "seating_capacity": vehicle.seating_capacity, "cargo_capacity_kg": vehicle.cargo_capacity_kg,
            "ambulance_verified": bool(vehicle.is_ambulance and vehicle.ambulance_verified),
            "distance_km": round(distance, 2) if distance is not None else None,
            "_sort_distance": distance,
            "reasons": ["VERIFIED_OWNER", "ADMINISTRATOR_VERIFIED_OPERATIONAL_STATUS"],
            "limitations": ["Distance is not road travel time or a safe route assessment."]})

    for shelter in db.query(Shelter).filter(Shelter.status == "ACTIVE", Shelter.operational_status == "OPERATIONAL", Shelter.operationally_suitable.is_(True)).all():
        if shelter.organization_id:
            owner = db.get(Organization, shelter.organization_id)
            if not organization_operationally_eligible(db, owner):
                continue
            shelter_offer = db.query(DisasterSupportOffer).filter(
                DisasterSupportOffer.disaster_id == disaster.id,
                DisasterSupportOffer.organization_id == shelter.organization_id,
                DisasterSupportOffer.shelter_id == shelter.id,
                DisasterSupportOffer.offer_type == "SHELTER",
                DisasterSupportOffer.status.in_(["OFFERED", "ACTIVE"]),
            ).first()
            if not shelter_offer or (shelter_offer.available_from and shelter_offer.available_from > now) or (shelter_offer.available_until and shelter_offer.available_until <= now):
                continue
        capacity = shelter.total_capacity - shelter.current_occupancy - shelter.reserved_occupancy
        if capacity <= 0:
            continue
        distance = _safe_distance(shelter.latitude, shelter.longitude, request)
        if distance is None and not area_matches([shelter.address], request):
            continue
        facilities = shelter.facilities if isinstance(shelter.facilities, list) else list(shelter.facilities.keys()) if isinstance(shelter.facilities, dict) else []
        accessibility = shelter.accessibility if isinstance(shelter.accessibility, dict) else {}
        candidates.append({"kind": "SHELTER", "shelter_id": shelter.id, "shelter_name": shelter.name,
                           "address": shelter.address, "organization_id": shelter.organization_id,
                           "total_capacity": shelter.total_capacity, "current_occupancy": shelter.current_occupancy,
                           "reserved_occupancy": shelter.reserved_occupancy, "facilities": facilities,
                           "accessibility": accessibility, "available_capacity": capacity,
                           "distance_km": round(distance, 2) if distance is not None else None,
                           "_sort_distance": distance,
                           "reasons": ["ADMINISTRATOR_CONFIRMED_OPERATIONAL_SUITABILITY"],
                           "limitations": ["Zone or distance does not guarantee shelter safety."]})

    volunteer_offers = db.query(DisasterSupportOffer, Organization).join(Organization,
        Organization.id == DisasterSupportOffer.organization_id).filter(
            DisasterSupportOffer.disaster_id == disaster.id, DisasterSupportOffer.offer_type == "VOLUNTEERS",
            DisasterSupportOffer.status.in_(["OFFERED", "ACTIVE"])).all()
    for offer, organization in volunteer_offers:
        if not organization_operationally_eligible(db, organization):
            continue
        if offer.available_from and offer.available_from > now or offer.available_until and offer.available_until <= now:
            continue
        if not area_matches([offer.operational_area, organization.operational_areas], request):
            continue
        candidates.append({"kind": "NGO_VOLUNTEER_CAPACITY", "organization_reference": organization.public_reference_id,
            "available_capacity": offer.volunteer_capacity, "reasons": ["VERIFIED_NGO", "ACTIVE_DISASTER_VOLUNTEER_OFFER"],
            "limitations": ["Individual volunteer eligibility and workload are revalidated before assignment."]})

    candidates.sort(key=lambda item: (item.get("_sort_distance") is None, item.get("_sort_distance") or float("inf"), item["kind"]))
    required = requirements
    for name, quantity in required.items():
        matched = sum(c.get("available_quantity", 0) for c in candidates if c.get("kind") == "INVENTORY" and c.get("resource", "").casefold() == str(name).casefold())
        if isinstance(quantity, (int, float)) and matched < quantity:
            shortages.append({"resource": name, "required": quantity, "available": matched, "shortage": quantity - matched})
    candidates = candidates[:max(1, min(limit, 100))]
    for candidate in candidates:
        candidate.pop("_sort_distance", None)
    return {
        "request_reference": request.public_reference_id,
        "disaster_reference": disaster.public_reference_id,
        "category": category_values,
        "priority": request.priority,
        "zone": request.location_zone,
        "candidates": candidates,
        "shortages": shortages,
        "recommendation_only": True,
    }


def support_offers_allowed(disaster: DisasterEvent) -> bool:
    return allows_support_offers(disaster)
