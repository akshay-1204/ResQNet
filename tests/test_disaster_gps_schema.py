from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from app.schemas.disaster import DisasterCreate


def test_disaster_gps_coordinates_require_a_complete_pair():
    base = {
        "event_name": "Test Flood",
        "disaster_type": "FLOOD",
        "affected_location": "Test Location",
        "severity": "HIGH",
        "started_at": datetime.now(timezone.utc),
    }

    complete = DisasterCreate(**base, latitude=17.385, longitude=78.4867)
    assert complete.latitude == 17.385

    with pytest.raises(ValidationError, match="provided together"):
        DisasterCreate(**base, latitude=17.385)
