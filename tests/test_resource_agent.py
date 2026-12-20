
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database.database import engine
from database_safety import assert_application_test_database
from app.models.models import (
    User,
    Citizen,
    DisasterEvent,
    ReliefRequest,
    Organization,
    OrganizationApplicant,
    Resource,
    Inventory,
    DisasterSupportOffer,
    AuditLog,
)
from conftest import make_test_user, record_synthetic_manual_identity_review
from app.schemas.resource_agent import ResourceAgentResult
from app.ai.agents.resource_agent import (
    analyze_resource_request,
    build_resource_graph,
)


@pytest.fixture
def resource_test_data():
    # Never connect these tests to the development DB.
    assert_application_test_database(engine)

    test_engine = create_engine(
        engine.url.set(database="resqnet_test_db")
    )

    try:
        with test_engine.connect() as connection:
            # Begin BEFORE executing any SQL.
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
                    user = make_test_user(db, "CITIZEN", name="Resource Agent Test User")
                    representative = make_test_user(db, "ORGANIZATION")
                    record_synthetic_manual_identity_review(db, representative, reviewer)

                    citizen = Citizen(
                        user_id=user.id,
                        location="Test Area",
                    )

                    disaster = DisasterEvent(
                        event_name="Resource Test Flood",
                        disaster_type="FLOOD",
                        affected_location="Test Area",
                        severity="HIGH",
                        status="ACTIVE",
                        started_at=datetime.now(timezone.utc),
                        expected_end_at=datetime.now(timezone.utc) + timedelta(days=1),
                        supported_relief_categories=["FOOD", "WATER"],
                    )

                    organization = Organization(
                        name="Resource Test Organization",
                        address="Test Address",
                        contact_email=f"org-{unique}@example.com",
                        contact_phone=representative.phone,
                        verification_status="VERIFIED",
                        identity_verification_status="VERIFIED",
                        registration_verification_status="VERIFIED",
                        operational_areas=[{"district": "Test District"}],
                        contact_verified_at=representative.phone_verified_at,
                        verified_at=datetime.now(timezone.utc),
                        reviewed_by_id=reviewer.id,
                    )

                    db.add_all([
                        citizen,
                        disaster,
                        organization,
                    ])
                    db.flush()
                    db.add(OrganizationApplicant(user_id=representative.id, organization_id=organization.id))
                    db.add(AuditLog(
                        user_id=reviewer.id,
                        action="ORGANIZATION_CONTACT_PHONE_MANUALLY_VERIFIED",
                        entity_type="ORGANIZATION",
                        entity_id=organization.id,
                        description="Synthetic isolated test fixture.",
                    ))

                    # Unique category ensures no accidental
                    # match with existing database records.
                    missing_category = (
                        f"TEST_MISSING_{unique.upper()}"
                    )

                    request = ReliefRequest(
                        citizen_id=citizen.id,
                        disaster_id=disaster.id,
                        description="Food and water required",
                        location="Test Area",
                        state="Test State",
                        district="Test District",
                        city="Test City",
                        people_count=20,
                        assistance_type=[
                            "FOOD",
                            "WATER",
                            missing_category,
                        ],
                    )

                    invalid_category_request = ReliefRequest(
                        citizen_id=citizen.id,
                        disaster_id=disaster.id,
                        description="Invalid assistance format",
                        location="Test Area",
                        state="Test State",
                        district="Test District",
                        city="Test City",
                        people_count=2,
                        assistance_type={"category": "FOOD"},
                    )

                    db.add_all([
                        request,
                        invalid_category_request,
                    ])
                    db.flush()

                    food = Resource(
                        resource_name="Test Rice",
                        category="FOOD",
                        unit="kg",
                    )

                    water = Resource(
                        resource_name="Test Drinking Water",
                        category="WATER",
                        unit="liters",
                    )

                    db.add_all([food, water])
                    db.flush()

                    food_inventory = Inventory(
                        organization_id=organization.id,
                        resource_id=food.id,
                        available_quantity=150,
                        reserved_quantity=20,
                    )

                    water_inventory = Inventory(
                        organization_id=organization.id,
                        resource_id=water.id,
                        available_quantity=300,
                        reserved_quantity=50,
                    )

                    db.add_all([
                        food_inventory,
                        water_inventory,
                    ])
                    db.flush()
                    db.add_all([
                        DisasterSupportOffer(
                            organization_id=organization.id,
                            disaster_id=disaster.id,
                            resource_id=food.id,
                            inventory_id=food_inventory.id,
                            quantity=150,
                            unit="kg",
                            operational_area={"district": "Test District"},
                        ),
                        DisasterSupportOffer(
                            organization_id=organization.id,
                            disaster_id=disaster.id,
                            resource_id=water.id,
                            inventory_id=water_inventory.id,
                            quantity=300,
                            unit="liters",
                            operational_area={"district": "Test District"},
                        ),
                    ])
                    db.flush()

                    yield {
                        "db": db,
                        "request_id": request.id,
                        "invalid_category_request_id": (
                            invalid_category_request.id
                        ),
                        "food_inventory_id": food_inventory.id,
                        "water_inventory_id": water_inventory.id,
                        "missing_category": missing_category,
                    }

            finally:
                if transaction.is_active:
                    transaction.rollback()

    finally:
        test_engine.dispose()


def get_seeded_recommendations(data, result):
    seeded_ids = {
        data["food_inventory_id"],
        data["water_inventory_id"],
    }

    return {
        item.inventory_id: item
        for item in result.recommended_resources
        if item.inventory_id in seeded_ids
    }


def test_resource_matching(resource_test_data):
    data = resource_test_data

    result = analyze_resource_request(
        db=data["db"],
        request_id=data["request_id"],
    )

    assert isinstance(result, ResourceAgentResult)
    assert result.people_count == 20

    recommendations = get_seeded_recommendations(
        data, result
    )

    assert len(recommendations) == 2

    assert (
        recommendations[data["food_inventory_id"]].category
        == "FOOD"
    )

    assert (
        recommendations[data["water_inventory_id"]].category
        == "WATER"
    )

    print("Resource category matching: PASS")


def test_available_quantities(resource_test_data):
    data = resource_test_data

    result = analyze_resource_request(
        data["db"], data["request_id"]
    )

    items = get_seeded_recommendations(data, result)

    assert (
        items[data["food_inventory_id"]].available_quantity
        == 150
    )

    assert (
        items[data["water_inventory_id"]].available_quantity
        == 300
    )

    print("Available quantities: PASS")


def test_reserved_quantities(resource_test_data):
    data = resource_test_data

    result = analyze_resource_request(
        data["db"], data["request_id"]
    )

    items = get_seeded_recommendations(data, result)

    assert (
        items[data["food_inventory_id"]].reserved_quantity
        == 20
    )

    assert (
        items[data["water_inventory_id"]].reserved_quantity
        == 50
    )

    print("Reserved quantities: PASS")


def test_missing_inventory(resource_test_data):
    data = resource_test_data

    result = analyze_resource_request(
        data["db"], data["request_id"]
    )

    missing_key = (
        "inventory_for_"
        + data["missing_category"].lower()
    )

    assert missing_key in result.missing_information

    print("Missing inventory detection: PASS")


def test_unknown_demand(resource_test_data):
    data = resource_test_data

    result = analyze_resource_request(
        data["db"], data["request_id"]
    )

    items = get_seeded_recommendations(data, result)

    assert items

    for item in items.values():
        assert item.requested_quantity is None
        assert item.shortage_quantity is None
        assert item.can_fulfill is None

    assert result.insufficient_resources is None
    assert "requested_quantities" in result.missing_information

    print("Unknown demand handling: PASS")


def test_invalid_request(resource_test_data):
    data = resource_test_data

    with pytest.raises(ValueError, match="positive"):
        analyze_resource_request(data["db"], -1)

    with pytest.raises(ValueError, match="not found"):
        analyze_resource_request(
            data["db"], 999999999
        )

    with pytest.raises(
        ValueError,
        match="assistance_type must be a list",
    ):
        analyze_resource_request(
            data["db"],
            data["invalid_category_request_id"],
        )

    print("Invalid request handling: PASS")


def test_langgraph_execution(resource_test_data):
    data = resource_test_data

    graph = build_resource_graph(data["db"])

    state = graph.invoke({
        "request_id": data["request_id"],
    })

    result = ResourceAgentResult.model_validate(
        state["result"]
    )

    assert result.request_id == data["request_id"]
    assert result.people_count == 20
    assert "FOOD" in result.assistance_required
    assert "WATER" in result.assistance_required

    print("Resource LangGraph execution: PASS")


def test_no_inventory_modifications(resource_test_data):
    data = resource_test_data
    db = data["db"]

    inventory_ids = [
        data["food_inventory_id"],
        data["water_inventory_id"],
    ]

    def stock_snapshot():
        db.flush()
        db.expire_all()

        inventories = (
            db.query(Inventory)
            .filter(Inventory.id.in_(inventory_ids))
            .all()
        )

        return {
            item.id: (
                item.available_quantity,
                item.reserved_quantity,
            )
            for item in inventories
        }

    before = stock_snapshot()

    analyze_resource_request(
        db=db,
        request_id=data["request_id"],
    )

    after = stock_snapshot()

    assert before == after

    print("Inventory unchanged: PASS")
