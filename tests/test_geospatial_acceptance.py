"""Focused regression coverage for location classification and eligibility."""
from datetime import datetime, timedelta, timezone
from math import asin, cos, degrees, radians, sin
from types import SimpleNamespace

import pytest

from app.schemas.relief import ReliefRequestCreate
from app.services.disaster_operations import disaster_eligibility, transition_disaster
import app.services.disaster_operations as disaster_operations
from app.services.geospatial import (
    EARTH_RADIUS_KM,
    classify_location,
    zone_for_distance,
)


NOW = datetime.now(timezone.utc)
EPICENTER = (17.0, 78.0)
RADII = (5.0, 10.0, 20.0)


def _point_at_distance(distance_km: float) -> tuple[float, float]:
    delta = 2 * asin(sin(distance_km / (2 * EARTH_RADIUS_KM)) / cos(radians(EPICENTER[0])))
    return EPICENTER[0], EPICENTER[1] + degrees(delta)


def _classify(distance_km: float, *, accuracy_m: float = 0.0, captured_at=None, **overrides):
    lat, lon = _point_at_distance(distance_km)
    arguments = {
        "latitude": lat,
        "longitude": lon,
        "epicenter_latitude": EPICENTER[0],
        "epicenter_longitude": EPICENTER[1],
        "red_radius_km": RADII[0],
        "yellow_radius_km": RADII[1],
        "green_radius_km": RADII[2],
        "config_version": 1,
        "accuracy_m": accuracy_m,
        "captured_at": captured_at or NOW,
        "confirmed": True,
        "source": "BROWSER_GPS",
        "now": NOW,
    }
    arguments.update(overrides)
    return classify_location(**arguments)


def test_red_yellow_green_and_outside_zone_classification():
    assert _classify(2).zone == "RED"
    assert _classify(7).zone == "YELLOW"
    assert _classify(15).zone == "GREEN"
    assert _classify(25).zone == "OUTSIDE"


@pytest.mark.parametrize(
    ("distance", "expected"),
    [(5.0, "RED"), (10.0, "YELLOW"), (20.0, "GREEN")],
)
def test_exact_zone_boundaries_are_uncertain(distance, expected):
    # Geometry uses inclusive upper bounds, while the classifier correctly
    # marks a point exactly on a boundary as uncertain.
    assert zone_for_distance(distance, *RADII) == expected
    result = _classify(distance, accuracy_m=5)
    assert result.zone == "UNKNOWN"
    assert result.reason == "LOCATION_UNCERTAINTY_OVERLAPS_ZONE_BOUNDARY"


def test_missing_or_invalid_coordinates_fail_closed():
    missing = _classify(2, latitude=None)
    invalid = _classify(2, latitude=95)
    assert missing.zone == "UNKNOWN"
    assert missing.reason == "CONFIRMED_COORDINATES_UNAVAILABLE"
    assert invalid.zone == "UNKNOWN"
    assert invalid.reason == "INVALID_LOCATION_OR_ZONE_CONFIGURATION"


def test_missing_zone_snapshot_configuration_fails_closed():
    result = _classify(2, red_radius_km=None, yellow_radius_km=None, green_radius_km=None, config_version=0)
    assert result.zone == "UNKNOWN"
    assert result.reason == "ZONE_CONFIGURATION_UNAVAILABLE"


def test_disaster_activation_requires_a_versioned_zone_snapshot():
    disaster = SimpleNamespace(
        status="DRAFT", latitude=EPICENTER[0], longitude=EPICENTER[1],
        red_radius_km=RADII[0], yellow_radius_km=RADII[1], green_radius_km=RADII[2],
        zone_config_version=0, started_at=NOW - timedelta(hours=1),
        expected_end_at=NOW + timedelta(hours=1),
    )
    with pytest.raises(ValueError, match="versioned geographic configuration"):
        transition_disaster(None, disaster, "ACTIVE", actor_id=1)
    assert disaster.status == "DRAFT"


def test_stale_capture_and_inaccurate_reading_fail_closed():
    stale = _classify(2, captured_at=NOW - timedelta(seconds=901))
    inaccurate = _classify(2, accuracy_m=201)
    assert stale.zone == "UNKNOWN"
    assert stale.reason == "LOCATION_TIMESTAMP_STALE_OR_INVALID"
    assert inaccurate.zone == "UNKNOWN"
    assert inaccurate.reason == "LOCATION_ACCURACY_TOO_LOW"


class _Query:
    def __init__(self, rows):
        self.rows = rows

    def filter(self, *conditions):
        for condition in conditions:
            field = getattr(getattr(condition, "left", None), "key", None)
            expected = getattr(getattr(condition, "right", None), "value", None)
            if field is not None:
                self.rows = [row for row in self.rows if getattr(row, field, None) == expected]
        return self

    def all(self):
        return self.rows


class _ReadOnlyEligibilitySession:
    def __init__(self, area):
        self.areas = area if isinstance(area, list) else [area]

    def query(self, _model):
        return _Query(self.areas)


class _FixedClock:
    @staticmethod
    def now(_tz=None):
        return NOW


def _eligibility_inputs(*, status="ACTIVE", started_at=None, expected_end_at=None,
                        area_status="ACTIVE", source="BROWSER_GPS", accuracy_m=5,
                        distance_km=2, category="FOOD"):
    latitude, longitude = _point_at_distance(distance_km)
    disaster = SimpleNamespace(
        id=17,
        status=status,
        started_at=started_at if started_at is not None else NOW - timedelta(hours=1),
        expected_end_at=expected_end_at if expected_end_at is not None else NOW + timedelta(hours=1),
        supported_relief_categories=["FOOD"],
        latitude=EPICENTER[0], longitude=EPICENTER[1],
        red_radius_km=RADII[0], yellow_radius_km=RADII[1], green_radius_km=RADII[2],
        zone_config_version=1,
    )
    area = SimpleNamespace(
        disaster_id=17, status=area_status, state="Test State", district="Test District", city="Test City",
        mandal=None, village=None, ward=None, locality=None, postal_code=None,
    )
    location = {
        "latitude": latitude, "longitude": longitude, "accuracy_m": accuracy_m,
        "captured_at": NOW, "source": source, "confirmed": True,
        "state": "Test State", "district": "Test District", "city": "Test City",
    }
    return disaster, _ReadOnlyEligibilitySession(area), location, category


def _eligibility(monkeypatch, **kwargs):
    monkeypatch.setattr(disaster_operations, "datetime", _FixedClock)
    disaster, db, location, category = _eligibility_inputs(**kwargs)
    return disaster_eligibility(db, disaster, location, category)


def test_active_disaster_valid_accurate_location_is_eligible(monkeypatch):
    code, _reason, result = _eligibility(monkeypatch)
    assert code == "ELIGIBLE"
    assert result.zone == "RED"
    assert result.uncertain is False


@pytest.mark.parametrize(
    "overrides",
    [
        {"status": "DRAFT"},
        {"expected_end_at": NOW - timedelta(seconds=1)},
        {"started_at": NOW + timedelta(seconds=1)},
    ],
    ids=["inactive-status", "expired", "future-start"],
)
def test_inactive_expired_and_future_disasters_return_inactive(monkeypatch, overrides):
    code, _reason, _result = _eligibility(monkeypatch, **overrides)
    assert code == "DISASTER_INACTIVE"


def test_closed_disaster_returns_closed_code(monkeypatch):
    code, _reason, _result = _eligibility(monkeypatch, status="CLOSED")
    assert code == "DISASTER_CLOSED"


def test_naive_disaster_timestamps_are_interpreted_as_utc(monkeypatch):
    code, _reason, _result = _eligibility(
        monkeypatch,
        started_at=(NOW - timedelta(hours=1)).replace(tzinfo=None),
        expected_end_at=(NOW + timedelta(hours=1)).replace(tzinfo=None),
    )
    assert code == "ELIGIBLE"


def test_inactive_affected_area_requires_manual_review(monkeypatch):
    code, _reason, _result = _eligibility(monkeypatch, area_status="INACTIVE")
    assert code == "MANUAL_REVIEW_REQUIRED"


def test_location_uncertainty_requires_review_but_is_not_disaster_inactive(monkeypatch):
    code, _reason, result = _eligibility(monkeypatch, distance_km=5, accuracy_m=10)
    assert code == "MANUAL_REVIEW_REQUIRED"
    assert result.zone == "UNKNOWN"
    assert result.uncertain is True


def test_manual_coordinates_can_be_uncertain_without_inactivation(monkeypatch):
    code, _reason, result = _eligibility(monkeypatch, source="MANUAL_COORDINATES")
    assert code == "ELIGIBLE"
    assert result.zone == "RED"
    assert result.uncertain is True


def test_unsupported_category_returns_category_code(monkeypatch):
    code, _reason, _result = _eligibility(monkeypatch, category="TEMPORARY_SHELTER")
    assert code == "CATEGORY_NOT_SUPPORTED"


def test_iso_request_timestamp_is_parsed_before_disaster_eligibility():
    """Mirror runner JSON input, then invoke the typed service contract."""
    point_lat, point_lon = EPICENTER
    payload = {
        "disaster_id": 7,
        "description": "SYNTHETIC_QA_ONLY five food packets",
        "location": "Synthetic test area",
        "people_count": 1,
        "assistance_type": ["FOOD"],
        "latitude": point_lat,
        "longitude": point_lon,
        "location_accuracy_m": 5,
        "location_source": "MANUAL_COORDINATES",
        "location_confirmed": True,
        "location_captured_at": NOW.isoformat(),
        "state": "Test State",
        "district": "Test District",
        "city": "Test City",
    }
    request = ReliefRequestCreate.model_validate(payload)
    assert isinstance(request.location_captured_at, datetime)
    precheck_captured_at = datetime.fromisoformat(payload["location_captured_at"])
    assert isinstance(precheck_captured_at, datetime)

    disaster = SimpleNamespace(
        id=7,
        status="ACTIVE",
        started_at=NOW - timedelta(hours=1),
        expected_end_at=NOW + timedelta(hours=1),
        supported_relief_categories=["FOOD"],
        latitude=point_lat,
        longitude=point_lon,
        red_radius_km=RADII[0],
        yellow_radius_km=RADII[1],
        green_radius_km=RADII[2],
        zone_config_version=1,
    )
    area = SimpleNamespace(
        disaster_id=7, status="ACTIVE", state="Test State", district="Test District", city="Test City",
        mandal=None, village=None, ward=None, locality=None, postal_code=None,
    )
    location = {
        "latitude": request.latitude,
        "longitude": request.longitude,
        "accuracy_m": request.location_accuracy_m,
        "captured_at": precheck_captured_at,
        "source": request.location_source,
        "confirmed": request.location_confirmed,
        "state": request.state,
        "district": request.district,
        "city": request.city,
    }

    code, _reason, classification = disaster_eligibility(
        _ReadOnlyEligibilitySession(area), disaster, location, request.assistance_type,
    )
    assert code == "ELIGIBLE"
    assert classification.zone == "RED"
    assert classification.config_version == 1


def test_outside_affected_area_is_not_eligible():
    far_lat, far_lon = _point_at_distance(25)
    disaster = SimpleNamespace(
        id=8,
        status="ACTIVE",
        started_at=NOW - timedelta(hours=1),
        expected_end_at=NOW + timedelta(hours=1),
        supported_relief_categories=["FOOD"],
        latitude=EPICENTER[0],
        longitude=EPICENTER[1],
        red_radius_km=RADII[0],
        yellow_radius_km=RADII[1],
        green_radius_km=RADII[2],
        zone_config_version=1,
    )
    area = SimpleNamespace(
        disaster_id=8, status="ACTIVE", state="Test State", district="Test District", city="Test City",
        mandal=None, village=None, ward=None, locality=None, postal_code=None,
    )
    location = {
        "latitude": far_lat, "longitude": far_lon, "accuracy_m": 0,
        "captured_at": NOW, "source": "BROWSER_GPS", "confirmed": True,
        "state": "Other State", "district": "Other District", "city": "Other City",
    }
    code, _reason, classification = disaster_eligibility(
        _ReadOnlyEligibilitySession(area), disaster, location, "FOOD",
    )
    assert classification.zone == "OUTSIDE"
    assert code == "OUTSIDE_AFFECTED_AREA"
