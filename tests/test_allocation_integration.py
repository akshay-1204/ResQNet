from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine, select, func
from sqlalchemy.orm import Session

from app.database.database import engine
from app.models.models import (
    User,
    Citizen,
    DisasterEvent,
    ReliefRequest,
    Allocation,
    ApprovalRequest,
    Shelter,
    Inventory,
)
from app.ai.agents.allocation_agent import (
    analyze_allocation_request,
)


@pytest.fixture
def allocation_test_context():
    test_url = engine.url.set(database="resqnet_test_db")
    test_engine = create_engine(test_url)

    db = None

    try:
        with test_engine.connect() as connection:
            transaction = connection.begin()

            try:
                actual_db = connection.exec_driver_sql(
                    "SELECT current_database()"
                ).scalar()

                assert actual_db == "resqnet_test_db"

                db = Session(
                    bind=connection,
                    join_transaction_mode="create_savepoint",
                )

                user = User(
                    full_name="Allocation Integration Citizen",
                    email="allocation-integration@example.com",
                    phone="9333333333",
                    hashed_password="test-only-not-for-login",
                    role="CITIZEN",
                    is_active=True,
                )
                db.add(user)
                db.flush()

                citizen = Citizen(
                    user_id=user.id,
                    location="Integration Test Location",
                )
                db.add(citizen)
                db.flush()

                disaster = DisasterEvent(
                    event_name="Allocation Integration Disaster",
                    disaster_type="FLOOD",
                    affected_location="Integration Test Location",
                    severity="HIGH",
                    status="ACTIVE",
                    started_at=datetime.now(timezone.utc),
                )
                db.add(disaster)
                db.flush()

                relief_request = ReliefRequest(
                    citizen_id=citizen.id,
                    disaster_id=disaster.id,
                    description="Five people need emergency support",
                    location="Integration Test Location",
                    people_count=5,
                    assistance_type=["FOOD"],
                )

                db.add(relief_request)
                db.flush()

                yield {
                    "db": db,
                    "request_id": relief_request.id,
                }

            finally:
                if db is not None:
                    db.close()

                transaction.rollback()

    finally:
        test_engine.dispose()


def count_rows(db, model):
    return db.scalar(select(func.count()).select_from(model))


def snapshot(db):
    return {
        "allocations": count_rows(db, Allocation),
        "approvals": count_rows(db, ApprovalRequest),
        "shelters": {
            shelter.id: shelter.current_occupancy
            for shelter in db.scalars(select(Shelter)).all()
        },
        "inventory": {
            inventory.id: (
                inventory.available_quantity,
                inventory.reserved_quantity,
            )
            for inventory in db.scalars(select(Inventory)).all()
        },
    }


def test_real_allocation_recommendation_is_read_only(
    allocation_test_context,
):
    db = allocation_test_context["db"]
    request_id = allocation_test_context["request_id"]

    before = snapshot(db)

    result = analyze_allocation_request(
        db=db,
        request_id=request_id,
    )

    assert result.request_id == request_id
    assert result.people_count == 5

    assert result.requires_human_approval is True
    assert result.allocation_created is False
    assert result.inventory_reserved is False
    assert result.shelter_occupancy_updated is False

    # No explicit quantities were provided.
    assert result.resources == []
    assert "explicit_resource_quantities_required" in result.missing_information

    db.expire_all()

    after = snapshot(db)

    assert after == before


def test_real_unmatched_inventory_rejected(
    allocation_test_context,
):
    db = allocation_test_context["db"]
    request_id = allocation_test_context["request_id"]

    before = snapshot(db)

    result = analyze_allocation_request(
        db=db,
        request_id=request_id,
        requested_quantities={999999999: 10},
    )
    assert result.resources == []
    assert result.unfulfilled_requirements[0]["shortage_quantity"] == 10
    assert result.allocation_created is False
    assert result.inventory_reserved is False

    db.expire_all()

    assert snapshot(db) == before


def test_nonexistent_request_rejected(
    allocation_test_context,
):
    db = allocation_test_context["db"]

    nonexistent_id = db.scalar(
        select(func.coalesce(func.max(ReliefRequest.id), 0))
    ) + 1000

    with pytest.raises(
        ValueError,
        match="Relief request not found",
    ):
        analyze_allocation_request(
            db=db,
            request_id=nonexistent_id,
        )
