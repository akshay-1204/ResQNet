
from datetime import datetime, timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database.database import engine
from database_safety import assert_application_test_database
from app.models.models import (
    User,
    Citizen,
    DisasterEvent,
    ReliefRequest,
    Shelter,
)
from app.ai.workflows.location_workflow import (
    build_location_workflow,
)
from app.schemas.location import LocationResult


def test_location_langgraph_workflow():
    # Use the dedicated test database only.
    assert_application_test_database(engine)

    test_engine = create_engine(
        engine.url.set(database="resqnet_test_db")
    )

    try:
        with test_engine.connect() as connection:
            transaction = connection.begin()

            try:
                database_name = connection.exec_driver_sql(
                    "SELECT current_database()"
                ).scalar()

                assert database_name == "resqnet_test_db"

                with Session(
                    bind=connection,
                    join_transaction_mode="create_savepoint",
                ) as db:

                    user = User(
                        full_name="Location Workflow Test",
                        email="location-workflow-test@example.com",
                        phone="9000000003",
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
                        event_name="LangGraph Test Flood",
                        disaster_type="FLOOD",
                        affected_location="Test Disaster Area",
                        severity="HIGH",
                        status="ACTIVE",
                        started_at=datetime.now(timezone.utc),
                    )
                    db.add(disaster)
                    db.flush()

                    relief_request = ReliefRequest(
                        citizen_id=citizen.id,
                        disaster_id=disaster.id,
                        description="Five people need rescue",
                        location="Test Location",
                        latitude=17.385,
                        longitude=78.4867,
                        people_count=5,
                        assistance_type=["RESCUE"],
                    )

                    shelter = Shelter(
                        name="Workflow Test Shelter",
                        address="Test Shelter Address",
                        manager_id=user.id,
                        total_capacity=100,
                        current_occupancy=40,
                        facilities=["FOOD", "WATER"],
                        status="ACTIVE",
                        latitude=17.390,
                        longitude=78.490,
                    )

                    db.add_all([relief_request, shelter])
                    db.flush()

                    # Build the LangGraph workflow.
                    workflow = build_location_workflow(db)

                    # Execute the Location Agent through LangGraph.
                    state = workflow.invoke({
                        "request_id": relief_request.id,
                        "shelter_limit": 5,
                        "location_result": None,
                    })

                    assert state["location_result"] is not None

                    result = LocationResult.model_validate(
                        state["location_result"]
                    )

                    # TEST 1: Request coordinates.
                    assert result.latitude == 17.385
                    assert result.longitude == 78.4867
                    print("LangGraph GPS retrieval: PASS")

                    # TEST 2: Associated disaster.
                    assert result.matched_disaster_id == disaster.id
                    assert (
                        result.matched_disaster_location
                        == "Test Disaster Area"
                    )
                    print("LangGraph disaster matching: PASS")

                    # TEST 3: Shelter capacity and distance.
                    matching_shelters = [
                        item for item in result.shelters
                        if item.shelter_id == shelter.id
                    ]

                    assert len(matching_shelters) == 1

                    matched = matching_shelters[0]

                    assert matched.available_capacity == 60
                    assert matched.distance_km is not None
                    assert matched.distance_km > 0

                    print("LangGraph shelter matching: PASS")

                    # TEST 4: Structured result.
                    assert isinstance(result, LocationResult)
                    # This fixture has no reviewed disaster-zone snapshot or
                    # explicit eligibility review, so the workflow must keep
                    # that prerequisite visible instead of claiming a full
                    # geographic validation.
                    assert result.missing_information == [
                        "authorized_eligibility_review"
                    ]

                    print("LangGraph structured output: PASS")

            finally:
                transaction.rollback()

    finally:
        test_engine.dispose()
