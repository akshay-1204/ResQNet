
from datetime import datetime, timedelta, timezone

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
    AffectedArea,
)
from app.services.disaster_operations import configuration_snapshot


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
                    expected_end_at=datetime.now(timezone.utc) + timedelta(days=1),
                    supported_relief_categories=["FOOD", "WATER", "RESCUE"],
                    latitude=17.385,
                    longitude=78.4867,
                    red_radius_km=5,
                    yellow_radius_km=10,
                    green_radius_km=20,
                )
                db.add(disaster)
                db.flush()

                db.add(AffectedArea(
                    disaster_id=disaster.id,
                    name="Synthetic GPS Test Area",
                    severity="HIGH",
                    state="Test State",
                    district="Test District",
                    city="Test City",
                    status="ACTIVE",
                ))
                db.flush()
                configuration_snapshot(
                    db, disaster, actor_id=None,
                    reason="Synthetic integration test geography",
                )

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
                                "location_accuracy_m": 20,
                                "location_source": "BROWSER_GPS",
                                "location_confirmed": True,
                                "location_captured_at": datetime.now(timezone.utc).isoformat(),
                                "state": "Test State",
                                "district": "Test District",
                                "city": "Test City",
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

                        # Address-only requests with insufficient geometry need review.
                        response_without_gps = client.post(
                            "/relief-requests/",
                            headers={"Idempotency-Key": "gps-test-without-location"},
                            json={
                                "disaster_id": disaster_id,
                                "description": "Three people need food",
                                "location": "Test Location",
                                "people_count": 3,
                                "assistance_type": ["FOOD"],
                                "state": "Test State",
                                "district": "Test District",
                                "city": "Test City",
                            },
                        )

                        assert response_without_gps.status_code == 422, response_without_gps.text
                        assert response_without_gps.json()["detail"]["code"] == "MANUAL_REVIEW_REQUIRED"
                        assert db.query(ReliefRequest).count() == 1
                        print("Address-only manual-review rule: PASS")

                        # A location correction must remain consented and fresh.
                        update_response = client.put(
                            f"/relief-requests/{data['id']}",
                            json={
                                "latitude": 17.400,
                                "longitude": 78.500,
                                "location_accuracy_m": 25,
                                "location_source": "BROWSER_GPS",
                                "location_confirmed": True,
                                "location_captured_at": datetime.now(timezone.utc).isoformat(),
                                "state": "Test State",
                                "district": "Test District",
                                "city": "Test City",
                            },
                        )

                        assert update_response.status_code == 200, (
                            update_response.text
                        )

                        updated_data = update_response.json()

                        assert updated_data["latitude"] == 17.400
                        assert updated_data["longitude"] == 78.500

                        db.expire_all()

                        updated_request = db.get(ReliefRequest, data["id"])

                        assert updated_request is not None
                        assert updated_request.latitude == 17.400
                        assert updated_request.longitude == 78.500

                        print("GPS API update: PASS")

                        # Changing coordinates without renewed consent is rejected.
                        partial_response = client.put(
                            f"/relief-requests/{data['id']}",
                            json={
                                "latitude": 17.500,
                                "longitude": 78.4867,
                            },
                        )

                        assert partial_response.status_code == 422, partial_response.text
                        assert partial_response.json()["detail"]["code"] == "MANUAL_REVIEW_REQUIRED"

                        db.expire_all()

                        unchanged_request = db.get(
                            ReliefRequest,
                            data["id"],
                        )

                        assert unchanged_request is not None
                        assert unchanged_request.latitude == 17.400
                        assert unchanged_request.longitude == 78.500

                        print("Unconfirmed location correction rejected: PASS")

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
