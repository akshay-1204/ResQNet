from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.api.routes.volunteers import router
from app.database.database import engine
from database_safety import assert_application_test_database
from app.database.db import get_db
from app.models.models import User, Volunteer
from app.api.routes.identity import router as identity_router
from conftest import make_test_user, session_bearer_headers


def test_volunteer_profile_availability_and_verification_api():
    """Exercise the Volunteer API in a rollback-only test database session."""
    assert_application_test_database(engine)

    test_engine = create_engine(
        engine.url.set(database="resqnet_test_db")
    )
    test_app = FastAPI()
    test_app.include_router(router)
    test_app.include_router(identity_router)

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
                    admin_user = make_test_user(db, "ADMIN", name="Volunteer API Test Admin")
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
                        coordinator_user,
                    ])
                    db.flush()

                    def override_get_db():
                        yield db

                    test_app.dependency_overrides[get_db] = (
                        override_get_db
                    )
                    volunteer_headers = session_bearer_headers(db, volunteer_user)
                    admin_headers = session_bearer_headers(db, admin_user)
                    coordinator_headers = session_bearer_headers(db, coordinator_user)

                    try:
                        with TestClient(test_app) as client:
                            created = client.post(
                                "/volunteers/",
                                headers=volunteer_headers,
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
                                headers=volunteer_headers,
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
                                == "UNAVAILABLE"
                            )

                            availability = client.patch(
                                "/volunteers/me/availability",
                                headers=volunteer_headers,
                                json={"availability_status": "ON_DUTY"},
                            )
                            assert availability.status_code == 409

                            directory = client.get("/volunteers/", headers=coordinator_headers)
                            assert directory.status_code == 200
                            assert volunteer_id in {
                                item["id"] for item in directory.json()
                            }

                            forbidden = client.patch(
                                f"/volunteers/{volunteer_id}/verification",
                                headers=coordinator_headers,
                                json={"verification_status": "VERIFIED"},
                            )
                            assert forbidden.status_code == 403

                            verified = client.patch(
                                f"/volunteers/{volunteer_id}/verification",
                                headers=admin_headers,
                                json={"verification_status": "VERIFIED"},
                            )
                            # Administrator role alone cannot bypass the
                            # identity, phone, profile and readiness gates.
                            assert verified.status_code == 409, verified.text

                            identity = client.post(
                                "/identity/verifications",
                                headers=volunteer_headers,
                                json={
                                    "identity_type": "ALTERNATIVE",
                                    "method": "MANUAL",
                                    "purpose": "Synthetic test of manual identity review",
                                    "consent": True,
                                },
                            )
                            assert identity.status_code == 201, identity.text
                            verification_id = identity.json()["id"]
                            under_review = client.patch(
                                f"/identity/admin/verifications/{verification_id}",
                                headers=admin_headers,
                                json={"status": "UNDER_REVIEW", "remarks": "Synthetic evidence review started"},
                            )
                            assert under_review.status_code == 200, under_review.text
                            identity_approved = client.patch(
                                f"/identity/admin/verifications/{verification_id}",
                                headers=admin_headers,
                                json={
                                    "status": "VERIFIED",
                                    "remarks": "Synthetic evidence reviewed in isolated test",
                                    "manual_evidence_reviewed": True,
                                    "manual_evidence_type": "ALTERNATIVE_GOVERNMENT_ID_IN_PERSON",
                                },
                            )
                            assert identity_approved.status_code == 200, identity_approved.text
                            manual_phone = client.post(
                                "/identity/admin/manual-phone-verifications",
                                headers=admin_headers,
                                json={
                                    "public_reference_id": created.json()["public_reference_id"],
                                    "target": "RESPONDER_PHONE",
                                    "evidence_type": "IN_PERSON_DEVICE_CONTROL",
                                    "evidence_confirmed": True,
                                },
                            )
                            assert manual_phone.status_code == 200, manual_phone.text
                            under_review = client.patch(
                                f"/volunteers/{volunteer_id}/verification",
                                headers=admin_headers,
                                json={"verification_status": "UNDER_REVIEW", "remarks": "Synthetic review started"},
                            )
                            assert under_review.status_code == 200, under_review.text
                            final_approval = client.patch(
                                f"/volunteers/{volunteer_id}/verification",
                                headers=admin_headers,
                                json={"verification_status": "VERIFIED", "remarks": "Synthetic manual verification test"},
                            )
                            assert final_approval.status_code == 200, final_approval.text
                            available = client.patch(
                                "/volunteers/me/availability",
                                headers=volunteer_headers,
                                json={"availability_status": "AVAILABLE"},
                            )
                            assert available.status_code == 200, available.text
                            assert available.json()["availability_status"] == "AVAILABLE"

                            duplicate = client.post(
                                "/volunteers/",
                                headers=volunteer_headers,
                                json={"skills": ["RESCUE"]},
                            )
                            assert duplicate.status_code == 409

                    finally:
                        test_app.dependency_overrides.clear()

                    stored_profile = db.get(Volunteer, volunteer_id)
                    assert stored_profile.availability_status == "AVAILABLE"
                    assert stored_profile.verification_status == "VERIFIED"
            finally:
                if transaction.is_active:
                    transaction.rollback()
    finally:
        test_engine.dispose()
