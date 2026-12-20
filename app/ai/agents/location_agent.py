
from sqlalchemy.orm import Session

from app.models.models import Shelter, ReliefRequest, DisasterEvent
from app.schemas.location import ShelterLocation, LocationResult
from app.services.geospatial import haversine_distance_km
from app.services.disaster_operations import disaster_eligibility
from app.core.safe_tracing import traced


def haversine_distance(
    lat1: float,
    lon1: float,
    lat2: float,
    lon2: float,
) -> float:
    """
    Calculate the straight-line distance between
    two GPS coordinates in kilometers.

    This is not road distance or travel time.
    """

    return round(haversine_distance_km(lat1, lon1, lat2, lon2), 2)


def find_nearby_shelters(
    db: Session,
    latitude: float | None = None,
    longitude: float | None = None,
    limit: int = 5,
) -> list[ShelterLocation]:
    """
    Find active shelters with available capacity.

    When request and shelter GPS coordinates exist,
    calculate straight-line distance.

    Shelters without GPS are listed after shelters
    with calculated distances.
    """

    if (latitude is None) != (longitude is None):
        raise ValueError(
            "Latitude and longitude must be provided together"
        )

    if latitude is not None:
        haversine_distance(latitude, longitude, latitude, longitude)

    if limit <= 0:
        raise ValueError("Limit must be greater than zero")

    shelters = (
        db.query(Shelter)
        .filter(
            Shelter.status == "ACTIVE",
            Shelter.current_occupancy < Shelter.total_capacity,
        )
        .all()
    )

    results = []

    for shelter in shelters:
        available_capacity = (
            shelter.total_capacity - shelter.current_occupancy
        )

        distance_km = None

        if (
            latitude is not None
            and shelter.latitude is not None
            and shelter.longitude is not None
        ):
            distance_km = haversine_distance(
                latitude,
                longitude,
                shelter.latitude,
                shelter.longitude,
            )

        facilities = shelter.facilities

        if isinstance(facilities, list):
            facilities = [
                str(item) for item in facilities
            ]
        elif isinstance(facilities, dict):
            facilities = [
                str(key)
                for key, value in facilities.items()
                if value
            ]
        else:
            facilities = []

        results.append(
            ShelterLocation(
                shelter_id=shelter.id,
                name=shelter.name,
                address=shelter.address,
                available_capacity=available_capacity,
                facilities=facilities,
                latitude=shelter.latitude,
                longitude=shelter.longitude,
                distance_km=distance_km,
            )
        )

    # Rank known GPS distances before unknown distances.
    # Use shelter ID for deterministic ordering.
    results.sort(
        key=lambda shelter: (
            shelter.distance_km is None,
            shelter.distance_km
            if shelter.distance_km is not None
            else float("inf"),
            shelter.shelter_id,
        )
    )

    return results[:limit]


@traced("agent.location")
def analyze_request_location(
    db: Session,
    request_id: int,
    shelter_limit: int = 5,
) -> LocationResult:
    """
    Analyze a relief request's recorded location,
    associated disaster, and candidate shelters.

    Does not infer disaster boundaries or road safety.
    """

    relief_request = db.get(ReliefRequest, request_id)

    if relief_request is None:
        raise ValueError(
            f"Relief request {request_id} not found"
        )

    disaster = db.get(
        DisasterEvent,
        relief_request.disaster_id,
    )

    if disaster is None:
        raise ValueError(
            "Associated disaster event not found"
        )

    latitude = relief_request.latitude
    longitude = relief_request.longitude

    missing_information = []

    if not relief_request.location or not relief_request.location.strip():
        missing_information.append("location")

    if latitude is None or longitude is None:
        missing_information.append("gps_coordinates")

    location_context = {
        "latitude": latitude,
        "longitude": longitude,
        "accuracy_m": relief_request.location_accuracy_m,
        "captured_at": relief_request.location_captured_at,
        "source": relief_request.location_source,
        "confirmed": relief_request.location_confirmed,
        "state": relief_request.state,
        "district": relief_request.district,
        "city": relief_request.city,
        "mandal": relief_request.mandal,
        "village": relief_request.village,
        "ward": relief_request.ward,
        "locality": relief_request.locality,
        "postal_code": relief_request.postal_code,
    }
    eligibility_status, eligibility_reason, current_classification = disaster_eligibility(
        db, disaster, location_context, relief_request.assistance_type,
        require_fresh_capture=False,
    )
    if eligibility_status != "ELIGIBLE":
        missing_information.append("authorized_eligibility_review")

    shelters = find_nearby_shelters(
        db=db,
        latitude=latitude,
        longitude=longitude,
        limit=shelter_limit,
    )

    return LocationResult(
        requested_location=relief_request.location,
        latitude=latitude,
        longitude=longitude,
        matched_disaster_id=disaster.id,
        matched_disaster_location=disaster.affected_location,
        shelters=shelters,
        missing_information=missing_information,
        submitted_zone=relief_request.location_zone,
        submitted_config_version=relief_request.location_config_version,
        current_zone=current_classification.zone,
        current_distance_km=current_classification.distance_km,
        current_config_version=current_classification.config_version,
        location_uncertain=current_classification.uncertain,
        current_classified_at=current_classification.classified_at,
        eligibility_status=eligibility_status,
        eligibility_reason=eligibility_reason,
    )
