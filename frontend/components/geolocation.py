"""Optional browser location with no external service or automatic permission request."""
from math import isfinite
from pathlib import Path

import streamlit.components.v1 as components

_location_component = components.declare_component(
    # Version the component endpoint so Streamlit replaces already-mounted
    # iframes when the location confirmation UI changes.
    "resqnet_location_v2", path=str(Path(__file__).parent / "geolocation_widget")
)


def browser_location(key: str = "relief_browser_location"):
    return _location_component(key=key, default=None)


def coordinate_pair(value):
    if not isinstance(value, dict):
        raise ValueError("Press the location button and allow access, or enter coordinates manually.")
    latitude, longitude = value.get("latitude"), value.get("longitude")
    if isinstance(latitude, bool) or isinstance(longitude, bool):
        raise ValueError("Invalid GPS coordinates.")
    try:
        latitude, longitude = float(latitude), float(longitude)
    except (TypeError, ValueError):
        raise ValueError("Invalid GPS coordinates.") from None
    if not isfinite(latitude) or not isfinite(longitude) or not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
        raise ValueError("Invalid GPS coordinates.")
    return latitude, longitude


def location_observation(value):
    """Return confirmed browser metadata without asking for GPS until clicked."""
    if not isinstance(value, dict) or value.get("source") != "BROWSER_GPS" or value.get("incident_confirmed") is not True:
        raise ValueError("Confirm that this detected location is the actual incident location.")
    latitude, longitude = coordinate_pair(value)
    accuracy = value.get("accuracy_m")
    try:
        accuracy = float(accuracy)
    except (TypeError, ValueError):
        raise ValueError("The browser did not provide a valid location accuracy.") from None
    if accuracy < 0 or accuracy > 10000:
        raise ValueError("The detected location accuracy is outside the supported range.")
    captured_at = value.get("captured_at")
    if not isinstance(captured_at, str) or not captured_at:
        raise ValueError("The browser did not provide a location timestamp.")
    return {
        "latitude": latitude, "longitude": longitude,
        "location_accuracy_m": accuracy, "location_captured_at": captured_at,
        "location_source": "BROWSER_GPS", "location_confirmed": True,
    }
