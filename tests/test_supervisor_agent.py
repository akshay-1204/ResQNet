from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from app.models.models import User, ReliefRequest
from app.ai.agents.supervisor_agent import (
    build_supervisor_graph,
    analyze_supervisor_request,
)
from app.schemas.location import LocationResult
from app.schemas.shelter_agent import ShelterAgentResult
from app.schemas.resource_agent import ResourceAgentResult
from app.schemas.volunteer_agent import VolunteerAgentResult
from app.schemas.allocation_agent import AllocationAgentResult
from app.schemas.policy_agent import PolicyAgentResult


PREFIX = "app.ai.agents.supervisor_agent."


def make_db(role="RELIEF_COORDINATOR", active=True):
    db = MagicMock()

    user = SimpleNamespace(
        id=10,
        role=role,
        is_active=active,
    )

    request = SimpleNamespace(
        id=1,
        citizen_id=20,
        disaster_id=30,
        people_count=5,
        status="SUBMITTED",
        location="Test Location",
        contact_phone=None,
        latitude=None,
        longitude=None,
        location_uncertain=True,
        assistance_type=["FOOD"],
        resource_requirements={},
    )

    def get_object(model, object_id):
        if model is User and object_id == 10:
            return user

        if model is ReliefRequest and object_id == 1:
            return request

        return None

    db.get.side_effect = get_object

    return db, user


@pytest.fixture
def agent_mocks():
    location = LocationResult(
        requested_location="Test Location",
        latitude=None,
        longitude=None,
        matched_disaster_id=1,
        matched_disaster_location="Test Location",
        shelters=[],
        missing_information=["gps_coordinates"],
    )

    shelter = ShelterAgentResult(
        request_id=1,
        people_count=5,
        recommended_shelters=[],
        insufficient_capacity=True,
        missing_information=["gps_coordinates"],
    )

    resource = ResourceAgentResult(
        request_id=1,
        people_count=5,
        assistance_required=["FOOD"],
        recommended_resources=[],
        missing_information=["requested_quantities"],
        insufficient_resources=None,
    )

    volunteer = VolunteerAgentResult(
        request_id=1,
        assistance_required=["FOOD"],
        recommended_volunteers=[],
        missing_information=["matching_volunteers"],
        no_suitable_volunteers=True,
    )

    allocation = AllocationAgentResult(
        request_id=1,
        people_count=5,
        request_status="SUBMITTED",
        recommendation_summary="Human review is required.",
        missing_information=[
            "requested_quantities",
            "matching_volunteers",
        ],
    )

    policy = PolicyAgentResult(
        request_id=1,
        document_id=5,
        question="What policy applies?",
        answer="No verified evidence available.",
        sources=[],
        evidence_found=False,
        missing_information=["policy_evidence"],
        requires_human_review=True,
    )

    with ExitStack() as stack:
        mocks = {}

        for name, result in (
            ("analyze_request_location", location),
            ("analyze_shelter_request", shelter),
            ("analyze_resource_request", resource),
            ("analyze_volunteer_request", volunteer),
            ("analyze_allocation_request", allocation),
            ("analyze_policy_request", policy),
        ):
            mocks[name] = stack.enter_context(
                patch(
                    PREFIX + name,
                    return_value=result,
                )
            )

        yield mocks


def assert_no_database_writes(db):
    db.add.assert_not_called()
    db.flush.assert_not_called()
    db.commit.assert_not_called()
    db.delete.assert_not_called()


def test_supervisor_graph_compiles():
    db, _ = make_db()

    graph = build_supervisor_graph(db)

    assert graph is not None

    nodes = set(graph.get_graph().nodes)

    assert {
        "validate_request",
        "location_agent",
        "shelter_agent",
        "resource_agent",
        "volunteer_agent",
        "allocation_agent",
        "policy_agent",
        "prepare_result",
    }.issubset(nodes)


def test_coordinator_generates_combined_result(agent_mocks):
    db, user = make_db()

    result = analyze_supervisor_request(
        db=db,
        request_id=1,
        current_user=user,
    )

    assert result.request_id == 1
    assert result.request_status == "SUBMITTED"

    assert result.location.requested_location == "Test Location"
    assert result.shelter.request_id == 1
    assert result.resource.request_id == 1
    assert result.volunteer.request_id == 1
    assert result.allocation.request_id == 1

    assert result.policy is not None
    assert result.policy.evidence_found is False

    assert "gps_coordinates" in result.missing_information
    assert "requested_quantities" in result.missing_information
    assert "matching_volunteers" in result.missing_information

    # Duplicate missing-information entries must be merged.
    assert len(result.missing_information) == len(
        set(result.missing_information)
    )

    assert result.requires_human_approval is True
    assert result.allocation_created is False
    assert result.inventory_reserved is False
    assert result.notification_sent is False

    agent_mocks["analyze_policy_request"].assert_called_once()

    assert_no_database_writes(db)


def test_admin_can_run_supervisor(agent_mocks):
    db, user = make_db(role="ADMIN")

    result = analyze_supervisor_request(
        db=db,
        request_id=1,
        current_user=user,
    )

    assert result.request_id == 1
    assert result.requires_human_approval is True

    assert_no_database_writes(db)


@pytest.mark.parametrize(
    "role",
    ["CITIZEN", "VOLUNTEER"],
)
def test_unauthorized_roles_rejected(role, agent_mocks):
    db, user = make_db(role=role)

    with pytest.raises(PermissionError):
        analyze_supervisor_request(
            db=db,
            request_id=1,
            current_user=user,
        )

    agent_mocks["analyze_request_location"].assert_not_called()

    assert_no_database_writes(db)


def test_inactive_user_rejected(agent_mocks):
    db, user = make_db(active=False)

    with pytest.raises(PermissionError):
        analyze_supervisor_request(
            db=db,
            request_id=1,
            current_user=user,
        )

    agent_mocks["analyze_request_location"].assert_not_called()

    assert_no_database_writes(db)


def test_policy_runs_only_when_requested(agent_mocks):
    db, user = make_db()

    result = analyze_supervisor_request(
        db=db,
        request_id=1,
        current_user=user,
        policy_document_id=5,
        policy_question="What policy applies?",
    )

    assert result.policy is not None
    assert result.policy.document_id == 5
    assert "policy_evidence" in result.missing_information

    agent_mocks["analyze_policy_request"].assert_called_once()

    call_kwargs = (
        agent_mocks["analyze_policy_request"].call_args.kwargs
    )

    assert call_kwargs["document_id"] == 5
    assert call_kwargs["request_id"] == 1
    assert call_kwargs["current_user"] is user

    assert_no_database_writes(db)


def test_agent_failure_is_not_silently_ignored(agent_mocks):
    db, user = make_db()

    agent_mocks[
        "analyze_resource_request"
    ].side_effect = RuntimeError("Simulated resource failure")

    with pytest.raises(
        RuntimeError,
        match="Simulated resource failure",
    ):
        analyze_supervisor_request(
            db=db,
            request_id=1,
            current_user=user,
        )

    agent_mocks[
        "analyze_allocation_request"
    ].assert_not_called()

    assert_no_database_writes(db)


def test_missing_request_rejected(agent_mocks):
    db, user = make_db()

    with pytest.raises(ValueError, match="not found"):
        analyze_supervisor_request(
            db=db,
            request_id=999,
            current_user=user,
        )

    agent_mocks[
        "analyze_request_location"
    ].assert_not_called()

    assert_no_database_writes(db)
