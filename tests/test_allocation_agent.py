from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from app.models.models import (
    DisasterEvent,
    ReliefRequest,
    Shelter,
    Volunteer,
    User,
    Inventory,
)
from app.ai.agents.allocation_agent import (
    build_allocation_graph,
    analyze_allocation_request,
)


def make_test_db(
    *,
    shelter_capacity=20,
    shelter_occupancy=5,
    inventory_available=100,
    assistance_type=None,
):
    db = MagicMock()

    objects = {
        (ReliefRequest, 1): SimpleNamespace(
            id=1,
            disaster_id=2,
            people_count=5,
            priority="MEDIUM",
            status="SUBMITTED",
            location_zone="RED",
            assistance_type=assistance_type or ["FOOD"],
            resource_requirements={},
            public_reference_id="RSQ-REQ-QA-000001",
        ),
        (DisasterEvent, 2): SimpleNamespace(
            id=2,
            public_reference_id="RSQ-DIS-QA-000001",
            zone_config_version=1,
        ),
        (Shelter, 10): SimpleNamespace(
            id=10,
            name="Test Relief Shelter",
            status="ACTIVE",
            total_capacity=shelter_capacity,
            current_occupancy=shelter_occupancy,
        ),
        (Volunteer, 20): SimpleNamespace(
            id=20,
            user_id=30,
            verification_status="VERIFIED",
            availability_status="AVAILABLE",
        ),
        (User, 30): SimpleNamespace(
            id=30,
            is_active=True,
        ),
        (Inventory, 40): SimpleNamespace(
            id=40,
            available_quantity=inventory_available,
        ),
    }

    db.get.side_effect = (
        lambda model, object_id: objects.get(
            (model, object_id)
        )
    )

    return db


def mock_agent_results(*, inventory_available=100):
    shelter_result = SimpleNamespace(
        missing_information=[],
        recommended_shelters=[
            SimpleNamespace(
                shelter_id=10,
                name="Test Relief Shelter",
                can_accommodate=True,
                total_capacity=20,
                available_capacity=15,
                current_occupancy=5,
                reserved_occupancy=0,
                accessibility={},
                facilities=[],
                reason="Sufficient capacity",
            )
        ],
    )

    resource_result = SimpleNamespace(
        missing_information=["requested_quantities"],
        recommended_resources=[
            SimpleNamespace(
                inventory_id=40,
                resource_id=50,
                resource_name="Drinking Water",
                unit="bottles",
                category="WATER",
                available_quantity=inventory_available,
                reserved_quantity=0,
                dispatched_quantity=0,
                damaged_quantity=0,
                availability_checked_at=None,
                offer_id=60,
                reason="Verified test inventory offer",
                limitations=[],
            )
        ],
        vehicle_candidates=[],
        ngo_candidates=[],
    )

    volunteer_result = SimpleNamespace(
        missing_information=[],
        recommended_volunteers=[
            SimpleNamespace(
                volunteer_id=20,
                public_reference_id="RSQ-VOL-QA-000020",
                available_capacity=1,
                active_assignments=0,
                reason="Verified available volunteer",
            )
        ],
    )

    return (
        shelter_result,
        resource_result,
        volunteer_result,
    )


@pytest.fixture
def mocked_agents():
    shelter, resource, volunteer = mock_agent_results()

    with (
        patch(
            "app.ai.agents.allocation_agent."
            "analyze_shelter_request",
            return_value=shelter,
        ),
        patch(
            "app.ai.agents.allocation_agent."
            "analyze_resource_request",
            return_value=resource,
        ),
        patch(
            "app.ai.agents.allocation_agent."
            "analyze_volunteer_request",
            return_value=volunteer,
        ),
    ):
        yield


def test_allocation_graph_compiles():
    db = make_test_db()

    graph = build_allocation_graph(db)

    assert graph is not None


def test_valid_allocation_recommendation(mocked_agents):
    db = make_test_db(assistance_type=["FOOD", "SHELTER"])

    result = analyze_allocation_request(
        db=db,
        request_id=1,
        requested_quantities={40: 10},
    )

    assert result.request_id == 1
    assert result.people_count == 5

    assert result.shelter is not None
    assert result.shelter.shelter_id == 10

    assert result.volunteer is not None
    assert result.volunteer.volunteer_id == 20

    assert len(result.resources) == 1
    assert result.resources[0].requested_quantity == 10

    assert result.requires_human_approval is True
    assert result.allocation_created is False
    assert result.inventory_reserved is False
    assert result.shelter_occupancy_updated is False

    db.add.assert_not_called()
    db.commit.assert_not_called()
    db.flush.assert_not_called()
    db.delete.assert_not_called()


def test_missing_resource_quantities_not_invented(mocked_agents):
    db = make_test_db()

    result = analyze_allocation_request(
        db=db,
        request_id=1,
    )

    assert result.resources == []
    assert "explicit_resource_quantities_required" in result.missing_information
    assert result.inventory_reserved is False

    db.commit.assert_not_called()


def test_insufficient_inventory_rejected(mocked_agents):
    db = make_test_db(inventory_available=4)
    _, resource, volunteer = mock_agent_results(inventory_available=4)
    result = analyze_allocation_request(
        db=db,
        request_id=1,
        requested_quantities={40: 10},
        resource_result=resource,
        volunteer_result=volunteer,
    )

    assert result.resources[0].proposed_quantity == 4
    assert result.resources[0].shortage_quantity == 6
    assert result.fulfillment_status == "PARTIAL"
    assert result.allocation_created is False
    assert result.inventory_reserved is False

    db.commit.assert_not_called()


def test_unmatched_inventory_rejected(mocked_agents):
    db = make_test_db()

    result = analyze_allocation_request(
        db=db,
        request_id=1,
        requested_quantities={999: 10},
    )

    assert result.resources == []
    assert result.unfulfilled_requirements == [{
        "inventory_id": 999,
        "requested_quantity": 10,
        "proposed_quantity": 0,
        "shortage_quantity": 10,
        "reason": "No currently eligible disaster-specific offer references this inventory.",
    }]
    assert result.allocation_created is False
    assert result.inventory_reserved is False

    db.commit.assert_not_called()


def test_insufficient_shelter_capacity(mocked_agents):
    db = make_test_db(
        shelter_capacity=10,
        shelter_occupancy=9,
        assistance_type=["SHELTER"],
    )
    shelter, resource, volunteer = mock_agent_results()
    shelter.recommended_shelters[0].total_capacity = 10
    shelter.recommended_shelters[0].available_capacity = 1
    shelter.recommended_shelters[0].can_accommodate = False
    with (
        patch("app.ai.agents.allocation_agent.analyze_shelter_request", return_value=shelter),
        patch("app.ai.agents.allocation_agent.analyze_resource_request", return_value=resource),
        patch("app.ai.agents.allocation_agent.analyze_volunteer_request", return_value=volunteer),
    ):
        result = analyze_allocation_request(db=db, request_id=1)

    assert result.shelter is None

    assert (
        "shelter_with_sufficient_verified_capacity"
        in result.missing_information
    )

    assert result.shelter_occupancy_updated is False
    db.commit.assert_not_called()


def test_invalid_requested_quantity_rejected(mocked_agents):
    db = make_test_db()

    with pytest.raises(ValueError, match="positive integers"):
        analyze_allocation_request(
            db=db,
            request_id=1,
            requested_quantities={40: -5},
        )

    db.commit.assert_not_called()


def test_missing_relief_request_rejected(mocked_agents):
    db = make_test_db()

    with pytest.raises(ValueError, match="Relief request not found"):
        analyze_allocation_request(
            db=db,
            request_id=999,
        )

    db.commit.assert_not_called()
