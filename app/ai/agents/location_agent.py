
from math import radians, sin, cos, asin, sqrt
from sqlalchemy.orm import Session

from app.models.models import Shelter, ReliefRequest, DisasterEvent
from app.schemas.location import ShelterLocation, LocationResult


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

    for latitude in (lat1, lat2):
        if not -90 <= latitude <= 90:
            raise ValueError("Latitude must be between -90 and 90")

    for longitude in (lon1, lon2):
        if not -180 <= longitude <= 180:
            raise ValueError("Longitude must be between -180 and 180")

    earth_radius_km = 6371.0088

    lat1_rad = radians(lat1)
    lon1_rad = radians(lon1)
    lat2_rad = radians(lat2)
    lon2_rad = radians(lon2)

    delta_lat = lat2_rad - lat1_rad
    delta_lon = lon2_rad - lon1_rad

    a = (
        sin(delta_lat / 2) ** 2
        + cos(lat1_rad)
        * cos(lat2_rad)
        * sin(delta_lon / 2) ** 2
    )

    a = min(1.0, max(0.0, a))

    distance = 2 * earth_radius_km * asin(sqrt(a))

    return round(distance, 2)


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
    )
