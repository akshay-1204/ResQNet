
from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database.database import engine
from app.models.models import (
    User,
    Citizen,
    DisasterEvent,
    ReliefRequest,
    Shelter,
)
from app.schemas.location import LocationResult
from app.ai.agents.location_agent import analyze_request_location


def test_location_analysis():
    # Use only the dedicated test database.
    assert engine.url.database != "resqnet_test_db"

    test_engine = create_engine(
        engine.url.set(database="resqnet_test_db")
    )

    try:
        with test_engine.connect() as connection:
            actual_database = connection.exec_driver_sql(
                "SELECT current_database()"
            ).scalar()

            assert actual_database == "resqnet_test_db"

        with test_engine.connect() as connection:
            transaction = connection.begin()

            try:
                with Session(
                    bind=connection,
                    join_transaction_mode="create_savepoint",
                ) as db:

                    # Create a temporary test user.
                    user = User(
                        full_name="Location Analysis Test User",
                        email="location-analysis-test@example.com",
                        phone="9000000002",
                        hashed_password="test-only-not-for-login",
                        role="CITIZEN",
                        is_active=True,
                    )
                    db.add(user)
                    db.flush()

                    citizen = Citizen(
                        user_id=user.id,
                        location="Test Location",
                    )
                    db.add(citizen)
                    db.flush()

                    disaster = DisasterEvent(
                        event_name="Location Analysis Test Flood",
                        disaster_type="FLOOD",
                        affected_location="Test Disaster Area",
                        severity="HIGH",
                        status="ACTIVE",
                        started_at=datetime.now(timezone.utc),
                    )
                    db.add(disaster)
                    db.flush()

                    # First request includes GPS coordinates.
                    gps_request = ReliefRequest(
                        citizen_id=citizen.id,
                        disaster_id=disaster.id,
                        description="Five people need rescue",
                        location="Test Location",
                        latitude=17.385,
                        longitude=78.4867,
                        people_count=5,
                        assistance_type=["RESCUE"],
                    )

                    # Second request has no GPS coordinates.
                    no_gps_request = ReliefRequest(
                        citizen_id=citizen.id,
                        disaster_id=disaster.id,
                        description="Three people need food",
                        location="Test Location",
                        people_count=3,
                        assistance_type=["FOOD"],
                    )

                    shelter = Shelter(
                        name="Location Analysis Test Shelter",
                        address="Test Shelter Address",
                        manager_id=user.id,
                        total_capacity=100,
                        current_occupancy=30,
                        facilities=["FOOD", "WATER"],
                        status="ACTIVE",
                        latitude=17.390,
                        longitude=78.490,
                    )

                    db.add_all([
                        gps_request,
                        no_gps_request,
                        shelter,
                    ])
                    db.flush()

                    # TEST 1: Analyze a GPS-enabled request.
                    result = analyze_request_location(
                        db=db,
                        request_id=gps_request.id,
                    )

                    assert isinstance(result, LocationResult)
                    assert result.requested_location == "Test Location"
                    assert result.latitude == 17.385
                    assert result.longitude == 78.4867

                    print("Request GPS retrieval: PASS")

                    # TEST 2: Verify disaster association.
                    assert result.matched_disaster_id == disaster.id
                    assert (
                        result.matched_disaster_location
                        == "Test Disaster Area"
                    )

                    print("Disaster matching: PASS")

                    # TEST 3: Verify shelter results.
                    matching_shelters = [
                        item for item in result.shelters
                        if item.shelter_id == shelter.id
                    ]

                    assert len(matching_shelters) == 1

                    matched_shelter = matching_shelters[0]

                    assert matched_shelter.available_capacity == 70
                    assert matched_shelter.distance_km is not None
                    assert matched_shelter.distance_km > 0

                    print("Shelter matching and distance: PASS")

                    # TEST 4: Analyze a request without GPS.
                    no_gps_result = analyze_request_location(
                        db=db,
                        request_id=no_gps_request.id,
                    )

                    assert no_gps_result.latitude is None
                    assert no_gps_result.longitude is None
                    assert (
                        "gps_coordinates"
                        in no_gps_result.missing_information
                    )

                    assert all(
                        item.distance_km is None
                        for item in no_gps_result.shelters
                    )

                    print("Missing GPS handling: PASS")

                    # TEST 5: Reject unknown request IDs.
                    unknown_id = max(
                        gps_request.id,
                        no_gps_request.id,
                    ) + 1000000

                    with pytest.raises(
                        ValueError,
                        match="not found",
                    ):
                        analyze_request_location(
                            db=db,
                            request_id=unknown_id,
                        )

                    print("Unknown request handling: PASS")

            finally:
                transaction.rollback()

    finally:
        test_engine.dispose()
