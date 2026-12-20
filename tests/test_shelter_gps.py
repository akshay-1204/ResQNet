
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database.database import engine
from database_safety import assert_application_test_database
from app.database.db import get_db
from app.core.dependencies import get_current_user
from app.api.routes.shelters import router
from app.models.models import User, Shelter


def test_shelter_gps_api():
    # Ensure the development database stays untouched.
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
                        full_name="Shelter GPS Test Admin",
                        email="shelter-gps-admin@example.com",
                        phone="9000000008",
                        hashed_password="test-only",
                        role="ADMIN",
                        is_active=True,
                    )

                    db.add(admin)
                    db.flush()

                    def override_get_db():
                        yield db

                    test_app.dependency_overrides[get_db] = (
                        override_get_db
                    )
                    test_app.dependency_overrides[
                        get_current_user
                    ] = lambda: admin

                    try:
                        with TestClient(test_app) as client:
                            # TEST 1: Create shelter with GPS.
                            create_response = client.post(
                                "/shelters/",
                                json={
                                    "name": "GPS Test Shelter",
                                    "address": "Test Shelter Address",
                                    "manager_id": admin.id,
                                    "total_capacity": 100,
                                    "current_occupancy": 20,
                                    "facilities": ["FOOD", "WATER"],
                                    "latitude": 17.385,
                                    "longitude": 78.4867,
                                },
                            )

                            assert create_response.status_code == 201, (
                                create_response.text
                            )

                            created = create_response.json()

                            assert created["latitude"] == 17.385
                            assert created["longitude"] == 78.4867

                            shelter_id = created["id"]

                            db.expire_all()
                            stored = db.get(Shelter, shelter_id)

                            assert stored is not None
                            assert stored.latitude == 17.385
                            assert stored.longitude == 78.4867

                            print("Shelter GPS creation: PASS")
                            print("GPS database persistence: PASS")

                            # TEST 2: Update both GPS coordinates.
                            update_response = client.put(
                                f"/shelters/{shelter_id}",
                                json={
                                    "latitude": 17.400,
                                    "longitude": 78.500,
                                },
                            )

                            assert update_response.status_code == 200, (
                                update_response.text
                            )

                            updated = update_response.json()

                            assert updated["latitude"] == 17.400
                            assert updated["longitude"] == 78.500

                            print("Shelter GPS update: PASS")

                            # TEST 3: Update only latitude
                            # when longitude already exists.
                            partial_response = client.put(
                                f"/shelters/{shelter_id}",
                                json={"latitude": 17.450},
                            )

                            assert partial_response.status_code == 200, (
                                partial_response.text
                            )

                            assert (
                                partial_response.json()["latitude"]
                                == 17.450
                            )
                            assert (
                                partial_response.json()["longitude"]
                                == 78.500
                            )

                            print("Shelter partial GPS update: PASS")

                            # TEST 4: Create a shelter without GPS.
                            no_gps_response = client.post(
                                "/shelters/",
                                json={
                                    "name": "Shelter Without GPS",
                                    "address": "Test Address",
                                    "manager_id": admin.id,
                                    "total_capacity": 50,
                                    "current_occupancy": 5,
                                },
                            )

                            assert no_gps_response.status_code == 201, (
                                no_gps_response.text
                            )

                            no_gps = no_gps_response.json()

                            assert no_gps["latitude"] is None
                            assert no_gps["longitude"] is None

                            print("Shelter without GPS: PASS")

                            # TEST 5: Reject an incomplete GPS pair.
                            invalid_response = client.put(
                                f"/shelters/{no_gps['id']}",
                                json={"latitude": 17.385},
                            )

                            assert invalid_response.status_code == 422, (
                                invalid_response.text
                            )

                            db.expire_all()
                            unchanged = db.get(
                                Shelter, no_gps["id"]
                            )

                            assert unchanged.latitude is None
                            assert unchanged.longitude is None

                            print("Incomplete GPS pair rejected: PASS")

                    finally:
                        test_app.dependency_overrides.clear()

            finally:
                if transaction.is_active:
                    transaction.rollback()

    finally:
        test_engine.dispose()
