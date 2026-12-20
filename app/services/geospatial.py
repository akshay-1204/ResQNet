"""Privacy-conscious, provider-independent location and zoning primitives."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from math import asin, cos, isfinite, radians, sin, sqrt
import os

EARTH_RADIUS_KM = 6371.0088
VALID_ZONES = {"RED", "YELLOW", "GREEN", "OUTSIDE", "UNKNOWN"}


def validate_coordinates(latitude: float, longitude: float) -> tuple[float, float]:
    if isinstance(latitude, bool) or isinstance(longitude, bool):
        raise ValueError("Coordinates must be finite numbers")
    try:
        latitude, longitude = float(latitude), float(longitude)
    except (TypeError, ValueError):
        raise ValueError("Coordinates must be finite numbers") from None
    if not isfinite(latitude) or not isfinite(longitude):
        raise ValueError("Coordinates must be finite numbers")
    if not -90 <= latitude <= 90:
        raise ValueError("Latitude must be between -90 and 90")
    if not -180 <= longitude <= 180:
        raise ValueError("Longitude must be between -180 and 180")
    return latitude, longitude


def haversine_distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Return full precision great-circle distance; round only for display."""
    lat1, lon1 = validate_coordinates(lat1, lon1)
    lat2, lon2 = validate_coordinates(lat2, lon2)
    p1, p2 = radians(lat1), radians(lat2)
    dp, dl = radians(lat2 - lat1), radians(lon2 - lon1)
    a = sin(dp / 2) ** 2 + cos(p1) * cos(p2) * sin(dl / 2) ** 2
    a = min(1.0, max(0.0, a))
    return 2 * EARTH_RADIUS_KM * asin(sqrt(a))


def zone_for_distance(distance_km: float, red_radius_km: float, yellow_radius_km: float, green_radius_km: float) -> str:
    values = (distance_km, red_radius_km, yellow_radius_km, green_radius_km)
    if any(not isfinite(float(value)) for value in values):
        raise ValueError("Distance and zone radii must be finite")
    if not (0 < red_radius_km < yellow_radius_km < green_radius_km <= 500):
        raise ValueError("Zone radii must satisfy 0 < red < yellow < green <= 500 km")
    if distance_km < 0:
        raise ValueError("Distance cannot be negative")
    if distance_km <= red_radius_km:
        return "RED"
    if distance_km <= yellow_radius_km:
        return "YELLOW"
    if distance_km <= green_radius_km:
        return "GREEN"
    return "OUTSIDE"


def configured_location_thresholds() -> tuple[float, int]:
    try:
        accuracy = float(os.getenv("RESQNET_LOCATION_MAX_ACCURACY_M", "200"))
        freshness = int(os.getenv("RESQNET_LOCATION_MAX_AGE_SECONDS", "900"))
    except ValueError as exc:
        raise RuntimeError("Location thresholds must be valid numbers") from exc
    if not isfinite(accuracy) or not 1 <= accuracy <= 10000 or not 1 <= freshness <= 86400:
        raise RuntimeError("Location thresholds are outside supported operational limits")
    return accuracy, freshness


@dataclass(frozen=True)
class ZoneClassification:
    zone: str
    distance_km: float | None
    classified_at: datetime
    accuracy_m: float | None
    config_version: int
    confidence: str
    uncertain: bool
    reason: str | None = None


def classify_location(
    *, latitude: float | None, longitude: float | None,
    epicenter_latitude: float | None, epicenter_longitude: float | None,
    red_radius_km: float | None, yellow_radius_km: float | None, green_radius_km: float | None,
    config_version: int, accuracy_m: float | None = None, captured_at: datetime | None = None,
    confirmed: bool = False, source: str | None = None,
    require_fresh_capture: bool = True,
    now: datetime | None = None,
) -> ZoneClassification:
    """Classify a consented incident point against the supplied current zone configuration.

    Fresh capture age is enforced by default. Callers revalidating an already
    accepted incident location must explicitly set ``require_fresh_capture``
    to ``False``. Accuracy, confirmation, timestamp presence, future-clock
    rejection, and boundary uncertainty remain enforced in both modes.
    """
    timestamp = now or datetime.now(timezone.utc)
    def unknown(reason: str, distance: float | None = None, confidence: str = "UNCERTAIN"):
        return ZoneClassification("UNKNOWN", distance, timestamp, accuracy_m, config_version, confidence, True, reason)
    if not confirmed:
        return unknown("INCIDENT_LOCATION_NOT_CONFIRMED")
    if latitude is None or longitude is None or epicenter_latitude is None or epicenter_longitude is None:
        return unknown("CONFIRMED_COORDINATES_UNAVAILABLE")
    if None in (red_radius_km, yellow_radius_km, green_radius_km):
        return unknown("ZONE_CONFIGURATION_UNAVAILABLE")
    try:
        latitude, longitude = validate_coordinates(latitude, longitude)
        epicenter_latitude, epicenter_longitude = validate_coordinates(epicenter_latitude, epicenter_longitude)
        distance = haversine_distance_km(latitude, longitude, epicenter_latitude, epicenter_longitude)
        # Reuse strict finite and ordering checks.
        zone = zone_for_distance(distance, red_radius_km, yellow_radius_km, green_radius_km)
    except (ValueError, TypeError):
        return unknown("INVALID_LOCATION_OR_ZONE_CONFIGURATION")
    max_accuracy, max_age = configured_location_thresholds()
    try:
        accuracy = float(accuracy_m) if accuracy_m is not None and not isinstance(accuracy_m, bool) else float("nan")
    except (TypeError, ValueError):
        accuracy = float("nan")
    if not isfinite(accuracy) or accuracy < 0:
        return unknown("LOCATION_ACCURACY_UNAVAILABLE", distance, "LOW")
    if accuracy > max_accuracy:
        return unknown("LOCATION_ACCURACY_TOO_LOW", distance, "LOW")
    if captured_at is not None:
        if captured_at.tzinfo is None:
            captured_at = captured_at.replace(tzinfo=timezone.utc)
        age = (timestamp - captured_at.astimezone(timezone.utc)).total_seconds()
        if age < -60 or (require_fresh_capture and age > max_age):
            return unknown("LOCATION_TIMESTAMP_STALE_OR_INVALID", distance, "LOW")
    else:
        return unknown("LOCATION_TIMESTAMP_UNAVAILABLE", distance, "LOW")
    uncertainty_km = accuracy / 1000.0
    if any(abs(distance - boundary) <= uncertainty_km for boundary in (red_radius_km, yellow_radius_km, green_radius_km)):
        return unknown("LOCATION_UNCERTAINTY_OVERLAPS_ZONE_BOUNDARY", distance, "UNCERTAIN")
    confidence = "HIGH" if accuracy <= min(50.0, max_accuracy / 2) else "MEDIUM"
    if source != "BROWSER_GPS":
        confidence = "LOW"
    return ZoneClassification(zone, distance, timestamp, accuracy, config_version, confidence, confidence != "HIGH")
