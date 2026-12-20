
from datetime import datetime, timezone

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.main import app
from app.database.database import engine
from app.database.db import get_db
from app.core.dependencies import get_current_user
from app.models.models import (
    User,
    Citizen,
    DisasterEvent,
    ReliefRequest,
)


def test_relief_request_gps_integration():
    # Connect only to the dedicated test database.
    test_url = engine.url.set(database="resqnet_test_db")

    assert engine.url.database != "resqnet_test_db"

    test_engine = create_engine(test_url)

    try:
        # Confirm the actual database connection.
        with test_engine.connect() as connection:
            database_name = connection.exec_driver_sql(
                "SELECT current_database()"
            ).scalar()

            assert database_name == "resqnet_test_db"

        # Use an outer transaction to protect test data.
        with test_engine.connect() as connection:
            transaction = connection.begin()
            db = None

            try:
                db = Session(
                    bind=connection,
                    join_transaction_mode="create_savepoint",
                )

                # Create a test user.
                user = User(
                    full_name="GPS Test Citizen",
                    email="gps-test@example.com",
                    phone="9000000000",
                    hashed_password="test-only-not-for-login",
                    role="CITIZEN",
                    is_active=True,
                )
                db.add(user)
                db.flush()

                # Create the citizen profile.
                citizen = Citizen(
                    user_id=user.id,
                    location="Test Location",
                )
                db.add(citizen)

                # Create an active disaster event.
                disaster = DisasterEvent(
                    event_name="GPS Integration Test",
                    disaster_type="FLOOD",
                    affected_location="Test Location",
                    severity="HIGH",
                    status="ACTIVE",
                    started_at=datetime.now(timezone.utc),
                    supported_relief_categories=["FOOD", "WATER", "RESCUE"],
                )
                db.add(disaster)
                db.flush()

                disaster_id = disaster.id

                # Override database and authentication only for testing.
                def override_get_db():
                    yield db

                def override_get_current_user():
                    return user

                app.dependency_overrides[get_db] = override_get_db
                app.dependency_overrides[
                    get_current_user
                ] = override_get_current_user

                try:
                    with TestClient(app) as client:

                        # TEST 1: Create relief request with GPS.
                        response = client.post(
                            "/relief-requests/",
                            headers={"Idempotency-Key": "gps-test-with-location"},
                            json={
                                "disaster_id": disaster_id,
                                "description": "Five people need rescue",
                                "location": "Test Location",
                                "people_count": 5,
                                "assistance_type": ["RESCUE"],
                                "latitude": 17.385,
                                "longitude": 78.4867,
                            },
                        )

                        assert response.status_code == 201, response.text

                        data = response.json()

                        assert data["latitude"] == 17.385
                        assert data["longitude"] == 78.4867

                        saved_request = db.get(
                            ReliefRequest,
                            data["id"],
                        )

                        assert saved_request is not None
                        assert saved_request.latitude == 17.385
                        assert saved_request.longitude == 78.4867

                        print("GPS API creation: PASS")
                        print("GPS database persistence: PASS")

                        # TEST 2: Create relief request without GPS.
                        response_without_gps = client.post(
                            "/relief-requests/",
                            headers={"Idempotency-Key": "gps-test-without-location"},
                            json={
                                "disaster_id": disaster_id,
                                "description": "Three people need food",
                                "location": "Test Location",
                                "people_count": 3,
                                "assistance_type": ["FOOD"],
                            },
                        )

                        assert response_without_gps.status_code == 201, (
                            response_without_gps.text
                        )

                        no_gps_data = response_without_gps.json()

                        assert no_gps_data["latitude"] is None
                        assert no_gps_data["longitude"] is None

                        no_gps_request = db.get(
                            ReliefRequest,
                            no_gps_data["id"],
                        )

                        assert no_gps_request is not None
                        assert no_gps_request.latitude is None
                        assert no_gps_request.longitude is None

                        print("Request without GPS: PASS")

                        # TEST 3: Update a request with both GPS coordinates.
                        update_response = client.put(
                            f"/relief-requests/{no_gps_data['id']}",
                            json={
                                "latitude": 17.400,
                                "longitude": 78.500,
                            },
                        )

                        assert update_response.status_code == 200, (
                            update_response.text
                        )

                        updated_data = update_response.json()

                        assert updated_data["latitude"] == 17.400
                        assert updated_data["longitude"] == 78.500

                        db.expire_all()

                        updated_request = db.get(
                            ReliefRequest,
                            no_gps_data["id"],
                        )

                        assert updated_request is not None
                        assert updated_request.latitude == 17.400
                        assert updated_request.longitude == 78.500

                        print("GPS API update: PASS")

                        # TEST 4: Update only latitude when longitude exists.
                        partial_response = client.put(
                            f"/relief-requests/{data['id']}",
                            json={
                                "latitude": 17.500,
                            },
                        )

                        assert partial_response.status_code == 200, (
                            partial_response.text
                        )

                        partial_data = partial_response.json()

                        assert partial_data["latitude"] == 17.500
                        assert partial_data["longitude"] == 78.4867

                        print("GPS partial update: PASS")

                        # TEST 5: Reject latitude-only update
                        # when the request has no GPS coordinates.
                        third_response = client.post(
                            "/relief-requests/",
                            headers={"Idempotency-Key": "gps-test-third-request"},
                            json={
                                "disaster_id": disaster_id,
                                "description": "Two people need water",
                                "location": "Test Location",
                                "people_count": 2,
                                "assistance_type": ["WATER"],
                            },
                        )

                        assert third_response.status_code == 201, (
                            third_response.text
                        )

                        third_id = third_response.json()["id"]

                        invalid_response = client.put(
                            f"/relief-requests/{third_id}",
                            json={
                                "latitude": 17.600,
                            },
                        )

                        assert invalid_response.status_code == 422, (
                            invalid_response.text
                        )

                        db.expire_all()

                        unchanged_request = db.get(
                            ReliefRequest,
                            third_id,
                        )

                        assert unchanged_request is not None
                        assert unchanged_request.latitude is None
                        assert unchanged_request.longitude is None

                        print("Incomplete GPS pair rejected: PASS")

                finally:
                    app.dependency_overrides.pop(get_db, None)
                    app.dependency_overrides.pop(
                        get_current_user,
                        None,
                    )

            finally:
                if db is not None:
                    db.close()

                transaction.rollback()

    finally:
        test_engine.dispose()


if __name__ == "__main__":
    test_relief_request_gps_integration()
