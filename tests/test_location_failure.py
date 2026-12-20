
from datetime import datetime, timezone
from unittest.mock import patch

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
    AgentRun,
)


def test_location_agent_failure_tracking():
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
                assert connection.exec_driver_sql(
                    "SELECT current_database()"
                ).scalar() == "resqnet_test_db"

                with Session(
                    bind=connection,
                    join_transaction_mode="create_savepoint",
                ) as db:

                    user = User(
                        full_name="Failure Test Admin",
                        email="location-failure-admin@example.com",
                        phone="9000000006",
                        hashed_password="test-only",
                        role="ADMIN",
                        is_active=True,
                    )

                    citizen_user = User(
                        full_name="Failure Test Citizen",
                        email="location-failure-citizen@example.com",
                        phone="9000000007",
                        hashed_password="test-only",
                        role="CITIZEN",
                        is_active=True,
                    )

                    db.add_all([user, citizen_user])
                    db.flush()

                    citizen = Citizen(
                        user_id=citizen_user.id,
                        location="Test Location",
                    )
                    db.add(citizen)
                    db.flush()

                    disaster = DisasterEvent(
                        event_name="Failure Test Flood",
                        disaster_type="FLOOD",
                        affected_location="Test Area",
                        severity="HIGH",
                        status="ACTIVE",
                        started_at=datetime.now(timezone.utc),
                    )

                    db.add(disaster)
                    db.flush()

                    relief_request = ReliefRequest(
                        citizen_id=citizen.id,
                        disaster_id=disaster.id,
                        description="Emergency assistance needed",
                        location="Test Location",
                        people_count=2,
                        assistance_type=["RESCUE"],
                    )

                    db.add(relief_request)
                    db.flush()

                    request_id = relief_request.id

                    def override_get_db():
                        yield db

                    test_app.dependency_overrides[get_db] = override_get_db
                    test_app.dependency_overrides[get_current_user] = (
                        lambda: user
                    )

                    class FailingWorkflow:
                        def invoke(self, state):
                            raise RuntimeError(
                                "Simulated Location Agent failure"
                            )

                    try:
                        with patch(
                            "app.api.routes.location.build_location_workflow",
                            return_value=FailingWorkflow(),
                        ):
                            with TestClient(test_app) as client:
                                response = client.post(
                                    f"/location/analyze/{request_id}"
                                )

                        assert response.status_code == 500, (
                            response.text
                        )

                        print("Workflow failure HTTP 500: PASS")

                        db.expire_all()

                        runs = db.query(AgentRun).filter(
                            AgentRun.request_id == request_id,
                            AgentRun.agent_name == "LOCATION_AGENT",
                        ).all()

                        assert len(runs) == 1

                        run = runs[0]

                        assert run.execution_status == "FAILED"
                        assert run.completed_at is not None
                        assert run.input_data is None
                        assert run.output_data is None

                        print("Agent run FAILED status: PASS")
                        print("Sensitive GPS log minimization: PASS")

                    finally:
                        test_app.dependency_overrides.clear()

            finally:
                if transaction.is_active:
                    transaction.rollback()

    finally:
        test_engine.dispose()
