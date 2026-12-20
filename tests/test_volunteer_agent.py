
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select, func
from sqlalchemy.orm import Session

from app.database.database import engine
from database_safety import assert_application_test_database
from app.models.models import (
    User,
    Citizen,
    DisasterEvent,
    ReliefRequest,
    Volunteer,
    VolunteerDisasterAvailability,
    Allocation,
)
from conftest import make_test_user, record_synthetic_manual_identity_review
from app.schemas.volunteer_agent import VolunteerAgentResult
from app.ai.agents.volunteer_agent import (
    analyze_volunteer_request,
    build_volunteer_graph,
    normalize_skills,
)


@pytest.fixture
def volunteer_test_data():
    # Do not run against development or unexpected databases.
    assert_application_test_database(engine)

    test_engine = create_engine(
        engine.url.set(database="resqnet_test_db")
    )

    try:
        with test_engine.connect() as connection:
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
                    unique = uuid4().hex[:12]
                    reviewer = make_test_user(db, "ADMIN")
                    phone_base = 8000000000 + (
                        int(uuid4().hex[:8], 16) % 1000000000
                    )

                    def make_user(index, active=True):
                        user = User(
                            full_name=f"Volunteer Test User {index}",
                            email=f"vol-{index}-{unique}@example.com",
                            phone=str(phone_base + index),
                            hashed_password="test-only",
                            role="VOLUNTEER" if index else "CITIZEN",
                            is_active=active,
                        )
                        db.add(user)
                        db.flush()
                        return user

                    citizen_user = make_user(0)

                    citizen = Citizen(
                        user_id=citizen_user.id,
                        location="Test Area",
                    )

                    disaster = DisasterEvent(
                        event_name="Volunteer Test Flood",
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
                        description="Rescue and medical help needed",
                        location="Test Area",
                        state="Test State",
                        district="Test District",
                        city="Test City",
                        people_count=5,
                        assistance_type=["RESCUE", "MEDICAL"],
                    )

                    no_match_request = ReliefRequest(
                        citizen_id=citizen.id,
                        disaster_id=disaster.id,
                        description="Specialized assistance needed",
                        location="Test Area",
                        state="Test State",
                        district="Test District",
                        city="Test City",
                        people_count=2,
                        assistance_type=[
                            f"UNMATCHED_{unique.upper()}"
                        ],
                    )

                    db.add_all([request, no_match_request])
                    db.flush()

                    # Create volunteers with different
                    # verification, availability and skills.
                    definitions = {
                        "best": (
                            ["RESCUE", "MEDICAL"],
                            "AVAILABLE", "VERIFIED", True,
                        ),
                        "partial": (
                            {"RESCUE": True, "MEDICAL": False},
                            "AVAILABLE", "VERIFIED", True,
                        ),
                        "pending": (
                            ["RESCUE", "MEDICAL"],
                            "AVAILABLE", "PENDING", True,
                        ),
                        "on_duty": (
                            ["RESCUE", "MEDICAL"],
                            "ON_DUTY", "VERIFIED", True,
                        ),
                        "inactive": (
                            ["RESCUE", "MEDICAL"],
                            "AVAILABLE", "VERIFIED", False,
                        ),
                        "unmatched": (
                            ["DRIVING"],
                            "AVAILABLE", "VERIFIED", True,
                        ),
                        "unavailable": (
                            ["RESCUE"],
                            "UNAVAILABLE", "VERIFIED", True,
                        ),
                    }

                    volunteers = {}

                    for index, (name, values) in enumerate(
                        definitions.items(), start=1
                    ):
                        skills, availability, verification, active = values

                        user = make_user(index, active=active)

                        volunteer = Volunteer(
                            user_id=user.id,
                            skills=skills,
                            availability_status=availability,
                            verification_status=verification,
                            identity_verification_status="VERIFIED",
                            operational_readiness_status="READY",
                            operational_areas=[{"district": "Test District"}],
                        )

                        db.add(volunteer)
                        db.flush()
                        record_synthetic_manual_identity_review(db, user, reviewer)
                        db.add(VolunteerDisasterAvailability(
                            volunteer_id=volunteer.id,
                            disaster_id=disaster.id,
                            operational_area={"district": "Test District"},
                            available_from=datetime.now(timezone.utc) - timedelta(minutes=1),
                            available_until=datetime.now(timezone.utc) + timedelta(days=1),
                            skills=skills if isinstance(skills, list) else [
                                key for key, enabled in skills.items() if enabled is True
                            ],
                            capacity=1,
                            status="AVAILABLE",
                        ))
                        db.flush()

                        volunteers[name] = volunteer.id

                    yield {
                        "db": db,
                        "request_id": request.id,
                        "no_match_request_id": no_match_request.id,
                        "volunteers": volunteers,
                    }

            finally:
                if transaction.is_active:
                    transaction.rollback()

    finally:
        test_engine.dispose()


def test_skill_normalization():
    assert normalize_skills([
        " rescue ", "MEDICAL", "RESCUE"
    ]) == ["RESCUE", "MEDICAL"]

    assert normalize_skills({
        "rescue": True,
        "medical": False,
        "driving": True,
    }) == ["RESCUE", "DRIVING"]

    assert normalize_skills(None) == []
    assert normalize_skills("RESCUE") == []
    assert normalize_skills([123, None]) == []

    print("Volunteer skill normalization: PASS")


def test_skill_matching(volunteer_test_data):
    data = volunteer_test_data

    result = analyze_volunteer_request(
        db=data["db"],
        request_id=data["request_id"],
        volunteer_limit=100000,
    )

    assert isinstance(result, VolunteerAgentResult)

    by_id = {
        item.volunteer_id: item
        for item in result.recommended_volunteers
    }

    best = by_id[data["volunteers"]["best"]]
    partial = by_id[data["volunteers"]["partial"]]

    assert best.matched_skills == ["MEDICAL", "RESCUE"]
    assert best.match_score == 2

    assert partial.matched_skills == ["RESCUE"]
    assert partial.match_score == 1

    print("Volunteer skill matching: PASS")


def test_volunteer_eligibility(volunteer_test_data):
    data = volunteer_test_data

    result = analyze_volunteer_request(
        db=data["db"],
        request_id=data["request_id"],
        volunteer_limit=100000,
    )

    ids = {
        item.volunteer_id
        for item in result.recommended_volunteers
    }

    seeded = data["volunteers"]

    assert seeded["best"] in ids
    assert seeded["partial"] in ids

    for excluded in [
        "pending",
        "on_duty",
        "inactive",
        "unmatched",
        "unavailable",
    ]:
        assert seeded[excluded] not in ids

    print("Volunteer eligibility filtering: PASS")


def test_volunteer_ranking(volunteer_test_data):
    data = volunteer_test_data

    result = analyze_volunteer_request(
        db=data["db"],
        request_id=data["request_id"],
        volunteer_limit=100000,
    )

    ids = [
        item.volunteer_id
        for item in result.recommended_volunteers
    ]

    assert (
        ids.index(data["volunteers"]["best"])
        < ids.index(data["volunteers"]["partial"])
    )

    print("Volunteer ranking: PASS")


def test_no_matching_volunteers(volunteer_test_data):
    data = volunteer_test_data

    result = analyze_volunteer_request(
        db=data["db"],
        request_id=data["no_match_request_id"],
    )

    assert result.recommended_volunteers == []
    assert result.no_suitable_volunteers is True
    assert "eligible_disaster_available_volunteer" in result.missing_information

    print("No matching volunteers: PASS")


def test_invalid_request(volunteer_test_data):
    data = volunteer_test_data

    with pytest.raises(ValueError, match="positive"):
        analyze_volunteer_request(data["db"], -1)

    with pytest.raises(ValueError, match="not found"):
        analyze_volunteer_request(
            data["db"], 999999999
        )

    with pytest.raises(ValueError, match="greater than zero"):
        analyze_volunteer_request(
            data["db"], data["request_id"],
            volunteer_limit=0,
        )

    print("Volunteer request validation: PASS")


def test_langgraph_execution(volunteer_test_data):
    data = volunteer_test_data

    graph = build_volunteer_graph(data["db"])

    state = graph.invoke({
        "request_id": data["request_id"],
    })

    result = VolunteerAgentResult.model_validate(
        state["result"]
    )

    assert result.request_id == data["request_id"]
    assert "RESCUE" in result.assistance_required
    assert "MEDICAL" in result.assistance_required

    ids = {
        item.volunteer_id
        for item in result.recommended_volunteers
    }

    assert data["volunteers"]["best"] in ids

    print("Volunteer LangGraph workflow: PASS")


def test_no_database_modifications(volunteer_test_data):
    data = volunteer_test_data
    db = data["db"]

    volunteer_ids = list(data["volunteers"].values())

    def snapshot():
        db.flush()
        db.expire_all()

        rows = (
            db.query(Volunteer)
            .filter(Volunteer.id.in_(volunteer_ids))
            .all()
        )

        return {
            item.id: (
                item.availability_status,
                item.verification_status,
                item.skills,
            )
            for item in rows
        }

    before = snapshot()

    allocations_before = db.scalar(
        select(func.count()).select_from(Allocation)
    )

    analyze_volunteer_request(
        db=db,
        request_id=data["request_id"],
    )

    after = snapshot()

    allocations_after = db.scalar(
        select(func.count()).select_from(Allocation)
    )

    assert before == after
    assert allocations_before == allocations_after

    print("Volunteer database unchanged: PASS")
