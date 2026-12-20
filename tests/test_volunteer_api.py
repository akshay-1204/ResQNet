from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.api.routes.volunteers import router
from app.core.dependencies import get_current_user
from app.database.database import engine
from database_safety import assert_application_test_database
from app.database.db import get_db
from app.models.models import User, Volunteer


def test_volunteer_profile_availability_and_verification_api():
    """Exercise the Volunteer API in a rollback-only test database session."""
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
                    suffix = uuid4().hex[:10]
                    volunteer_user = User(
                        full_name="Volunteer API Test User",
                        email=f"volunteer-api-{suffix}@example.com",
                        phone=f"7{suffix[:9]}",
                        hashed_password="test-only",
                        role="VOLUNTEER",
                        is_active=True,
                    )
                    admin_user = User(
                        full_name="Volunteer API Test Admin",
                        email=f"volunteer-admin-{suffix}@example.com",
                        phone=f"8{suffix[:9]}",
                        hashed_password="test-only",
                        role="ADMIN",
                        is_active=True,
                    )
                    coordinator_user = User(
                        full_name="Volunteer API Test Coordinator",
                        email=f"volunteer-coordinator-{suffix}@example.com",
                        phone=f"9{suffix[:9]}",
                        hashed_password="test-only",
                        role="RELIEF_COORDINATOR",
                        is_active=True,
                    )
                    db.add_all([
                        volunteer_user,
                        admin_user,
                        coordinator_user,
                    ])
                    db.flush()

                    active_user = volunteer_user

                    def override_get_db():
                        yield db

                    def override_get_current_user():
                        return active_user

                    test_app.dependency_overrides[get_db] = (
                        override_get_db
                    )
                    test_app.dependency_overrides[get_current_user] = (
                        override_get_current_user
                    )

                    try:
                        with TestClient(test_app) as client:
                            created = client.post(
                                "/volunteers/",
                                json={
                                    "skills": ["RESCUE", "MEDICAL"],
                                    "training_details": "First-aid certified",
                                },
                            )
                            assert created.status_code == 201, created.text
                            volunteer_id = created.json()["id"]
                            assert (
                                created.json()["verification_status"]
                                == "PENDING"
                            )

                            updated = client.put(
                                "/volunteers/me",
                                json={
                                    "skills": ["RESCUE"],
                                    "training_details": "Updated training",
                                    "availability_status": "ON_DUTY",
                                },
                            )
                            assert updated.status_code == 200, updated.text
                            assert updated.json()["skills"] == ["RESCUE"]
                            assert (
                                updated.json()["availability_status"]
                                == "AVAILABLE"
                            )

                            availability = client.patch(
                                "/volunteers/me/availability",
                                json={"availability_status": "ON_DUTY"},
                            )
                            assert availability.status_code == 200
                            assert (
                                availability.json()["availability_status"]
                                == "ON_DUTY"
                            )

                            active_user = coordinator_user
                            directory = client.get("/volunteers/")
                            assert directory.status_code == 200
                            assert volunteer_id in {
                                item["id"] for item in directory.json()
                            }

                            forbidden = client.patch(
                                f"/volunteers/{volunteer_id}/verification",
                                json={"verification_status": "VERIFIED"},
                            )
                            assert forbidden.status_code == 403

                            active_user = admin_user
                            verified = client.patch(
                                f"/volunteers/{volunteer_id}/verification",
                                json={"verification_status": "VERIFIED"},
                            )
                            assert verified.status_code == 200, verified.text
                            assert (
                                verified.json()["verification_status"]
                                == "VERIFIED"
                            )

                            duplicate = client.post(
                                "/volunteers/",
                                json={"skills": ["RESCUE"]},
                            )
                            assert duplicate.status_code == 403

                    finally:
                        test_app.dependency_overrides.clear()

                    stored_profile = db.get(Volunteer, volunteer_id)
                    assert stored_profile.availability_status == "ON_DUTY"
                    assert stored_profile.verification_status == "VERIFIED"
            finally:
                if transaction.is_active:
                    transaction.rollback()
    finally:
        test_engine.dispose()
