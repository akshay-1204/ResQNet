
from datetime import datetime, timezone

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database.database import engine
from database_safety import assert_application_test_database
from app.database.db import get_db
from app.core.dependencies import get_current_user
from app.api.routes.location import router
from app.models.models import (
    User,
    Citizen,
    DisasterEvent,
    ReliefRequest,
    Shelter,
    AgentRun,
)


def test_location_api_admin_access():
    # Protect the development database.
    assert_application_test_database(engine)

    test_engine = create_engine(
        engine.url.set(database="resqnet_test_db")
    )

    test_app = FastAPI()
    test_app.include_router(router)

    try:
        with test_engine.connect() as connection:
            transaction = connection.begin()

            try:
                actual_database = connection.exec_driver_sql(
                    "SELECT current_database()"
                ).scalar()

                assert actual_database == "resqnet_test_db"

                with Session(
                    bind=connection,
                    join_transaction_mode="create_savepoint",
                ) as db:

                    admin = User(
                        full_name="Location API Test Admin",
                        email="location-api-admin@example.com",
                        phone="9000000004",
                        hashed_password="test-only",
                        role="ADMIN",
                        is_active=True,
                    )

                    citizen_user = User(
                        full_name="Location API Test Citizen",
                        email="location-api-citizen@example.com",
                        phone="9000000005",
                        hashed_password="test-only",
                        role="CITIZEN",
                        is_active=True,
                    )

                    db.add_all([admin, citizen_user])
                    db.flush()

                    citizen = Citizen(
                        user_id=citizen_user.id,
                        location="Test Location",
                    )
                    db.add(citizen)
                    db.flush()

                    disaster = DisasterEvent(
                        event_name="Location API Test Flood",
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
                        name="Location API Test Shelter",
                        address="Test Shelter Address",
                        manager_id=admin.id,
                        total_capacity=100,
                        current_occupancy=40,
                        facilities=["FOOD", "WATER"],
                        status="ACTIVE",
                        latitude=17.390,
                        longitude=78.490,
                    )

                    db.add_all([relief_request, shelter])
                    db.flush()

                    request_id = relief_request.id

                    # Override dependencies only in this test app.
                    def override_get_db():
                        yield db

                    def override_get_current_user():
                        return admin

                    test_app.dependency_overrides[get_db] = (
                        override_get_db
                    )
                    test_app.dependency_overrides[
                        get_current_user
                    ] = override_get_current_user

                    try:
                        with TestClient(test_app) as client:
                            response = client.post(
                                f"/location/analyze/{request_id}"
                            )

                        # TEST 1: Authorized access.
                        assert response.status_code == 200, (
                            response.text
                        )

                        print("Administrator access: PASS")

                        # TEST 2: Verify location analysis.
                        data = response.json()

                        assert data["latitude"] == 17.385
                        assert data["longitude"] == 78.4867
                        assert (
                            data["matched_disaster_id"]
                            == disaster.id
                        )

                        matching_shelters = [
                            item for item in data["shelters"]
                            if item["shelter_id"] == shelter.id
                        ]

                        assert len(matching_shelters) == 1
                        assert (
                            matching_shelters[0]["available_capacity"]
                            == 60
                        )

                        print("Location API analysis: PASS")

                        # TEST 3: Verify agent-run tracking.
                        agent_runs = (
                            db.query(AgentRun)
                            .filter(
                                AgentRun.request_id == request_id,
                                AgentRun.agent_name == "LOCATION_AGENT",
                            )
                            .all()
                        )

                        assert len(agent_runs) == 1

                        agent_run = agent_runs[0]

                        assert (
                            agent_run.execution_status
                            == "COMPLETED"
                        )

                        assert agent_run.completed_at is not None

                        print("Agent run tracking: PASS")

                        # TEST 4: Sensitive GPS data is
                        # not copied into agent-run logs.
                        assert agent_run.input_data is None
                        assert agent_run.output_data is None

                        print("GPS log minimization: PASS")

                    finally:
                        test_app.dependency_overrides.clear()

            finally:
                if transaction.is_active:
                    transaction.rollback()

    finally:
        test_engine.dispose()

