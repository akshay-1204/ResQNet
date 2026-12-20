
from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.database.database import engine
from database_safety import assert_application_test_database
from app.models.models import (
    User,
    Citizen,
    DisasterEvent,
    ReliefRequest,
    Shelter,
    Allocation,
)
from app.schemas.shelter_agent import ShelterAgentResult
from app.ai.agents.shelter_agent import (
    analyze_shelter_request,
    build_shelter_graph,
)


@pytest.fixture
def shelter_test_data():
    """
    Use the dedicated test DB and roll back all test data.
    Never run against the development database.
    """

    assert_application_test_database(engine)

    test_engine = create_engine(
        engine.url.set(database="resqnet_test_db")
    )

    try:
        with test_engine.connect() as connection:

    # Start the outer transaction before executing SQL.
            transaction = connection.begin()
            try:
                actual_db = connection.exec_driver_sql(
                    "SELECT current_database()"
                ).scalar()

                assert actual_db == "resqnet_test_db"


                with Session(
                    bind=connection,
                    join_transaction_mode="create_savepoint",
                ) as db:
                    

                    user = User(
                        full_name="Shelter Agent Test User",
                        email="shelter-agent-test@example.com",
                        phone="9000099911",
                        hashed_password="test-only",
                        role="CITIZEN",
                        is_active=True,
                    )

                    db.add(user)
                    db.flush()

                    citizen = Citizen(
                        user_id=user.id,
                        location="Test Area",
                    )

                    disaster = DisasterEvent(
                        event_name="Shelter Agent Test Flood",
                        disaster_type="FLOOD",
                        affected_location="Test Area",
                        severity="HIGH",
                        status="ACTIVE",
                        started_at=datetime.now(timezone.utc),
                    )

                    db.add_all([citizen, disaster])
                    db.flush()

                    request = ReliefRequest(
                        citizen_id=citizen.id,
                        disaster_id=disaster.id,
                        description="25 people need shelter",
                        location="Test Area",
                        latitude=17.385,
                        longitude=78.4867,
                        location_accuracy_m=20,
                        location_source="BROWSER_GPS",
                        location_confirmed=True,
                        location_captured_at=datetime.now(timezone.utc),
                        state="Test State",
                        district="Test District",
                        city="Test City",
                        people_count=25,
                        assistance_type=["SHELTER"],
                    )

                    no_gps_request = ReliefRequest(
                        citizen_id=citizen.id,
                        disaster_id=disaster.id,
                        description="Three people need shelter",
                        location="Test Area",
                        people_count=3,
                        assistance_type=["SHELTER"],
                    )

                    shelters = [
                        Shelter(
                            name="Small Near Shelter",
                            address="Near Address",
                            manager_id=user.id,
                            total_capacity=20,
                            current_occupancy=10,
                            facilities=["WATER"],
                            status="ACTIVE",
                            latitude=17.386,
                            longitude=78.487,
                            operational_status="OPERATIONAL",
                            operationally_suitable=True,
                        ),
                        Shelter(
                            name="Suitable Middle Shelter",
                            address="Middle Address",
                            manager_id=user.id,
                            total_capacity=50,
                            current_occupancy=10,
                            facilities=["FOOD", "WATER"],
                            status="ACTIVE",
                            latitude=17.390,
                            longitude=78.490,
                            operational_status="OPERATIONAL",
                            operationally_suitable=True,
                        ),
                        Shelter(
                            name="Suitable Far Shelter",
                            address="Far Address",
                            manager_id=user.id,
                            total_capacity=60,
                            current_occupancy=30,
                            facilities=["MEDICAL"],
                            status="ACTIVE",
                            latitude=17.450,
                            longitude=78.500,
                            operational_status="OPERATIONAL",
                            operationally_suitable=True,
                        ),
                        Shelter(
                            name="Full Test Shelter",
                            address="Full Address",
                            manager_id=user.id,
                            total_capacity=20,
                            current_occupancy=20,
                            status="ACTIVE",
                        ),
                        Shelter(
                            name="Inactive Test Shelter",
                            address="Inactive Address",
                            manager_id=user.id,
                            total_capacity=100,
                            current_occupancy=0,
                            status="INACTIVE",
                        ),
                    ]

                    db.add_all(
                        [request, no_gps_request, *shelters]
                    )
                    db.flush()

                    yield {
                        "db": db,
                        "request_id": request.id,
                        "no_gps_request_id": no_gps_request.id,
                        "shelter_ids": {
                            s.name: s.id for s in shelters
                        },
                    }

            finally:
                if transaction.is_active:
                    transaction.rollback()

    finally:
        test_engine.dispose()


def test_shelter_recommendation(shelter_test_data):
    data = shelter_test_data
    db = data["db"]

    result = analyze_shelter_request(
        db=db,
        request_id=data["request_id"],
        shelter_limit=100000,
    )

    assert isinstance(result, ShelterAgentResult)
    assert result.people_count == 25

    ids = data["shelter_ids"]

    recommendations = {
        s.shelter_id: s
        for s in result.recommended_shelters
    }

    middle = recommendations[
        ids["Suitable Middle Shelter"]
    ]
    far = recommendations[
        ids["Suitable Far Shelter"]
    ]
    near = recommendations[
        ids["Small Near Shelter"]
    ]

    assert middle.available_capacity == 40
    assert far.available_capacity == 30
    assert near.available_capacity == 10

    assert middle.can_accommodate is True
    assert far.can_accommodate is True
    assert near.can_accommodate is False

    assert result.insufficient_capacity is False

    assert ids["Full Test Shelter"] not in recommendations
    assert ids["Inactive Test Shelter"] not in recommendations

    print("Shelter capacity and filtering: PASS")


def test_shelter_ranking(shelter_test_data):
    data = shelter_test_data

    result = analyze_shelter_request(
        db=data["db"],
        request_id=data["request_id"],
        shelter_limit=100000,
    )

    ids = data["shelter_ids"]
    ordered_ids = [
        s.shelter_id
        for s in result.recommended_shelters
    ]

    assert (
        ordered_ids.index(ids["Suitable Middle Shelter"])
        < ordered_ids.index(ids["Suitable Far Shelter"])
    )

    assert (
        ordered_ids.index(ids["Suitable Far Shelter"])
        < ordered_ids.index(ids["Small Near Shelter"])
    )

    print("Capacity-first distance ranking: PASS")


def test_missing_gps(shelter_test_data):
    data = shelter_test_data

    result = analyze_shelter_request(
        db=data["db"],
        request_id=data["no_gps_request_id"],
        shelter_limit=100000,
    )

    assert "gps_coordinates" in result.missing_information

    assert all(
        shelter.distance_km is None
        for shelter in result.recommended_shelters
    )

    print("Missing GPS handling: PASS")


def test_invalid_request(shelter_test_data):
    data = shelter_test_data

    with pytest.raises(ValueError, match="positive"):
        analyze_shelter_request(
            db=data["db"],
            request_id=-1,
        )

    with pytest.raises(ValueError, match="not found"):
        analyze_shelter_request(
            db=data["db"],
            request_id=999999999,
        )

    with pytest.raises(ValueError, match="greater than zero"):
        analyze_shelter_request(
            db=data["db"],
            request_id=data["request_id"],
            shelter_limit=0,
        )

    print("Invalid request handling: PASS")


def test_no_shelter_candidates(
    shelter_test_data,
    monkeypatch,
):
    """
    Simulate a search returning no candidates.
    """

    import app.ai.agents.shelter_agent as agent_module

    monkeypatch.setattr(
        agent_module,
        "match_resources",
        lambda *args, **kwargs: {"candidates": []},
    )

    result = analyze_shelter_request(
        db=shelter_test_data["db"],
        request_id=shelter_test_data["request_id"],
    )

    assert result.recommended_shelters == []
    assert result.insufficient_capacity is True

    print("Empty candidate handling: PASS")


def test_shelter_limit(shelter_test_data):
    data = shelter_test_data

    result = analyze_shelter_request(
        db=data["db"],
        request_id=data["request_id"],
        shelter_limit=1,
    )

    assert len(result.recommended_shelters) == 1
    assert result.recommended_shelters[0].can_accommodate

    print("Shelter recommendation limit: PASS")


def test_langgraph_execution(shelter_test_data):
    data = shelter_test_data

    graph = build_shelter_graph(data["db"])

    state = graph.invoke({
        "request_id": data["request_id"],
    })

    result = ShelterAgentResult.model_validate(
        state["result"]
    )

    assert result.request_id == data["request_id"]
    assert result.people_count == 25
    assert result.recommended_shelters

    print("Shelter LangGraph workflow: PASS")


def test_no_database_modifications(shelter_test_data):
    data = shelter_test_data
    db = data["db"]

    ids = list(data["shelter_ids"].values())

    before_occupancy = {
        s.id: s.current_occupancy
        for s in db.query(Shelter)
        .filter(Shelter.id.in_(ids))
        .all()
    }

    before_allocations = db.scalar(
        select(func.count()).select_from(Allocation)
    )

    analyze_shelter_request(
        db=db,
        request_id=data["request_id"],
    )

    db.flush()
    db.expire_all()

    after_occupancy = {
        s.id: s.current_occupancy
        for s in db.query(Shelter)
        .filter(Shelter.id.in_(ids))
        .all()
    }

    after_allocations = db.scalar(
        select(func.count()).select_from(Allocation)
    )

    assert before_occupancy == after_occupancy
    assert before_allocations == after_allocations

    print("No allocation or occupancy changes: PASS")
