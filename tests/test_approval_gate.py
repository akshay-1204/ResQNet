
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from psycopg import connect
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.types import Command

from app.ai.workflows.persistent_approval_workflow import (
    build_persistent_approval_workflow,
)
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database.database import engine
from app.models.models import (
    User,
    Citizen,
    DisasterEvent,
    ReliefRequest,
    ApprovalRequest,
    Allocation,
    AdminMFACredential,
    AffectedArea,
    Shelter,
)

from app.ai.workflows.approval_gate import (
    verify_workflow_approval,
    verify_checkpoint_approval,
)



@pytest.fixture
def approval_gate_context():
    test_url = engine.url.set(
        database="resqnet_test_db"
    )

    test_engine = create_engine(test_url)

    try:
        with test_engine.connect() as connection:
            transaction = connection.begin()
            db = Session(
                bind=connection,
                join_transaction_mode="create_savepoint",
            )

            try:
                actual_db = connection.exec_driver_sql(
                    "SELECT current_database()"
                ).scalar()

                assert actual_db == "resqnet_test_db"

                suffix = uuid4().hex[:12]

                coordinator = User(
                    full_name="Approval Gate Coordinator",
                    email=f"gate-coord-{suffix}@example.com",
                    phone=f"91{int(suffix[:8], 16) % 100000000:08d}",
                    hashed_password="test-only",
                    # Critical allocation approval is an Administrator-only
                    # operation and also requires a confirmed MFA record.
                    role="ADMIN",
                    is_active=True,
                )

                citizen_user = User(
                    full_name="Approval Gate Citizen",
                    email=f"gate-citizen-{suffix}@example.com",
                    phone=f"92{int(suffix[:8], 16) % 100000000:08d}",
                    hashed_password="test-only",
                    role="CITIZEN",
                    is_active=True,
                )

                db.add_all([coordinator, citizen_user])
                db.flush()

                db.add(AdminMFACredential(
                    user_id=coordinator.id,
                    secret_ciphertext="test-only-encrypted-placeholder",
                    confirmed_at=datetime.now(timezone.utc),
                    recovery_code_digests=[],
                ))
                db.flush()

                citizen = Citizen(
                    user_id=citizen_user.id,
                    location="Approval Gate Test Location",
                )
                db.add(citizen)

                disaster = DisasterEvent(
                    event_name="Approval Gate Test Disaster",
                    disaster_type="FLOOD",
                    affected_location="Approval Gate Test Location",
                    severity="HIGH",
                    status="ACTIVE",
                    started_at=datetime.now(timezone.utc),
                    expected_end_at=datetime.now(timezone.utc) + timedelta(days=1),
                    supported_relief_categories=["SHELTER"],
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
                    name="Synthetic approval gate area",
                    severity="HIGH",
                    state="Test State",
                    district="Test District",
                    city="Test City",
                    status="ACTIVE",
                    created_by_id=coordinator.id,
                ))
                db.flush()
                from app.services.disaster_operations import configuration_snapshot
                configuration_snapshot(
                    db, disaster, coordinator.id,
                    "Synthetic approval gate geography",
                )

                request = ReliefRequest(
                    citizen_id=citizen.id,
                    disaster_id=disaster.id,
                    description="Emergency shelter required",
                    location="Approval Gate Test Location",
                    state="Test State",
                    district="Test District",
                    city="Test City",
                    latitude=17.385,
                    longitude=78.4867,
                    location_accuracy_m=20,
                    location_source="BROWSER_GPS",
                    location_confirmed=True,
                    location_captured_at=datetime.now(timezone.utc),
                    location_zone="RED",
                    location_uncertain=False,
                    people_count=3,
                    assistance_type=["SHELTER"],
                )
                db.add(request)
                db.flush()

                shelter = Shelter(
                    name="Synthetic checkpoint test shelter",
                    address="Test address",
                    manager_id=coordinator.id,
                    total_capacity=10,
                    current_occupancy=0,
                    latitude=17.385,
                    longitude=78.4867,
                    status="ACTIVE",
                    operational_status="OPERATIONAL",
                    operationally_suitable=True,
                )
                db.add(shelter)
                db.flush()

                workflow_id = f"approval-gate-{suffix}"

                approval = ApprovalRequest(
                    workflow_id=workflow_id,
                    request_id=request.id,
                    approval_type="ALLOCATION",
                    proposed_plan={
                        "shelter_id": shelter.id,
                        "volunteer_id": None,
                        "allocation_details": {
                            "recommendation_summary": "Synthetic proposal for checkpoint validation"
                        },
                        "proposal_reference": workflow_id,
                        "review_snapshot": {
                            "request_id": request.id,
                            "disaster_config_version": disaster.zone_config_version,
                            "location_zone": "RED",
                        },
                    },
                    decision="PENDING",
                )

                db.add(approval)
                db.flush()
                approval.proposed_plan = {
                    **approval.proposed_plan,
                    "proposal_version": approval.id,
                }
                db.flush()

                yield {
                    "db": db,
                    "workflow_id": workflow_id,
                    "request_id": request.id,
                    "coordinator_id": coordinator.id,
                    "citizen_id": citizen_user.id,
                    "approval": approval,
                }

            finally:
                db.close()
                transaction.rollback()

    finally:
        test_engine.dispose()


def test_pending_approval(approval_gate_context):
    ctx = approval_gate_context

    result = verify_workflow_approval(
        db=ctx["db"],
        workflow_id=ctx["workflow_id"],
        request_id=ctx["request_id"],
        acting_user_id=ctx["coordinator_id"],
    )

    assert result == "PENDING"


@pytest.mark.parametrize(
    "decision",
    ["APPROVED", "REJECTED"],
)
def test_completed_approval(
    approval_gate_context,
    decision,
):
    ctx = approval_gate_context
    approval = ctx["approval"]

    approval.decision = decision
    approval.approved_by = ctx["coordinator_id"]
    approval.decided_at = datetime.now(timezone.utc)

    ctx["db"].flush()

    result = verify_workflow_approval(
        db=ctx["db"],
        workflow_id=ctx["workflow_id"],
        request_id=ctx["request_id"],
        acting_user_id=ctx["coordinator_id"],
    )

    assert result == decision


def test_citizen_cannot_verify_approval(
    approval_gate_context,
):
    ctx = approval_gate_context

    with pytest.raises(PermissionError):
        verify_workflow_approval(
            db=ctx["db"],
            workflow_id=ctx["workflow_id"],
            request_id=ctx["request_id"],
            acting_user_id=ctx["citizen_id"],
        )


def test_wrong_workflow_id_rejected(
    approval_gate_context,
):
    ctx = approval_gate_context

    with pytest.raises(
        ValueError,
        match="No matching allocation approval",
    ):
        verify_workflow_approval(
            db=ctx["db"],
            workflow_id="incorrect-workflow-id",
            request_id=ctx["request_id"],
            acting_user_id=ctx["coordinator_id"],
        )


def test_missing_human_review_metadata_rejected(
    approval_gate_context,
):
    ctx = approval_gate_context

    ctx["approval"].decision = "APPROVED"
    ctx["db"].flush()

    with pytest.raises(
        ValueError,
        match="lacks human review metadata",
    ):
        verify_workflow_approval(
            db=ctx["db"],
            workflow_id=ctx["workflow_id"],
            request_id=ctx["request_id"],
            acting_user_id=ctx["coordinator_id"],
        )


def checkpoint_state(ctx):
    return {
        "workflow_id": ctx["workflow_id"],
        "request_id": ctx["request_id"],
        "approval_request_id": ctx["approval"].id,
        "initiated_by_user_id": ctx["coordinator_id"],
        "approval_decision": "PENDING",
        "workflow_status": "AWAITING_APPROVAL",
    }


def test_checkpoint_identity_matches_database(
    approval_gate_context,
):
    ctx = approval_gate_context

    result = verify_checkpoint_approval(
        db=ctx["db"],
        state=checkpoint_state(ctx),
        acting_user_id=ctx["coordinator_id"],
    )

    assert result == "PENDING"


def test_checkpoint_wrong_workflow_rejected(
    approval_gate_context,
):
    ctx = approval_gate_context
    state = checkpoint_state(ctx)
    state["workflow_id"] = "wrong-workflow"

    with pytest.raises(
        ValueError,
        match="does not match approval record",
    ):
        verify_checkpoint_approval(
            db=ctx["db"],
            state=state,
            acting_user_id=ctx["coordinator_id"],
        )


def test_checkpoint_wrong_request_rejected(
    approval_gate_context,
):
    ctx = approval_gate_context
    state = checkpoint_state(ctx)
    state["request_id"] = ctx["request_id"] + 1000000

    with pytest.raises(
        ValueError,
        match="does not match approval record",
    ):
        verify_checkpoint_approval(
            db=ctx["db"],
            state=state,
            acting_user_id=ctx["coordinator_id"],
        )


def test_checkpoint_wrong_approval_id_rejected(
    approval_gate_context,
):
    ctx = approval_gate_context
    state = checkpoint_state(ctx)
    state["approval_request_id"] = (
        ctx["approval"].id + 1000000
    )

    with pytest.raises(
        ValueError,
        match="Checkpoint approval record not found",
    ):
        verify_checkpoint_approval(
            db=ctx["db"],
            state=state,
            acting_user_id=ctx["coordinator_id"],
        )


def test_checkpoint_citizen_access_rejected(
    approval_gate_context,
):
    ctx = approval_gate_context

    with pytest.raises(PermissionError):
        verify_checkpoint_approval(
            db=ctx["db"],
            state=checkpoint_state(ctx),
            acting_user_id=ctx["citizen_id"],
        )


def test_checkpoint_approved_decision_verified(
    approval_gate_context,
):
    ctx = approval_gate_context
    approval = ctx["approval"]

    approval.decision = "APPROVED"
    approval.approved_by = ctx["coordinator_id"]
    approval.decided_at = datetime.now(timezone.utc)
    ctx["db"].flush()

    result = verify_checkpoint_approval(
        db=ctx["db"],
        state=checkpoint_state(ctx),
        acting_user_id=ctx["coordinator_id"],
    )

    assert result == "APPROVED"


def test_checkpoint_rejected_decision_verified(
    approval_gate_context,
):
    ctx = approval_gate_context
    approval = ctx["approval"]

    approval.decision = "REJECTED"
    approval.approved_by = ctx["coordinator_id"]
    approval.decided_at = datetime.now(timezone.utc)
    ctx["db"].flush()

    result = verify_checkpoint_approval(
        db=ctx["db"],
        state=checkpoint_state(ctx),
        acting_user_id=ctx["coordinator_id"],
    )

    assert result == "REJECTED"



@pytest.mark.parametrize(
    "decision",
    ["APPROVED", "REJECTED"],
)
def test_real_persistent_approval_workflow(
    approval_gate_context,
    decision,
):
    """
    Verify real DB approval decisions and checkpoint resume.

    Application changes are rolled back by the fixture.
    Checkpoint records persist in resqnet_test_db.

    An approval resumes the persisted graph and executes the linked plan;
    rejection completes without creating an allocation.
    """

    ctx = approval_gate_context
    db = ctx["db"]

    workflow_id = ctx["workflow_id"]

    url = engine.url.set(
        database="resqnet_test_db"
    )

    assert url.database == "resqnet_test_db"

    connection_url = url.set(
        drivername="postgresql"
    ).render_as_string(hide_password=False)

    state = {
        "workflow_id": workflow_id,
        "request_id": ctx["request_id"],
        "approval_request_id": ctx["approval"].id,
        "initiated_by_user_id": ctx["coordinator_id"],
        "approval_decision": "PENDING",
        "workflow_status": "ANALYZING",
    }

    config = {
        "configurable": {
            "thread_id": workflow_id,
        }
    }

    workflow = build_persistent_approval_workflow(
        db=db,
        acting_user_id=ctx["coordinator_id"],
        expected_workflow_id=workflow_id,
    )

    # Phase 1: Start workflow and pause for review.
    with connect(
        connection_url,
        autocommit=True,
    ) as conn:

        actual_db = conn.execute(
            "SELECT current_database()"
        ).fetchone()[0]

        assert actual_db == "resqnet_test_db"

        graph = workflow.compile(
            checkpointer=PostgresSaver(conn)
        )

        result = graph.invoke(
            state,
            config=config,
        )

        assert "__interrupt__" in result

        snapshot = graph.get_state(config)

        assert snapshot.next == (
            "await_human_approval",
        )

        assert snapshot.values["workflow_id"] == workflow_id

        print("Workflow paused for human approval")

    # Phase 2: Simulate an authenticated human
    # decision already recorded by the application.
    #
    # The decision endpoint itself is tested elsewhere.
    ctx["approval"].decision = decision
    ctx["approval"].approved_by = ctx["coordinator_id"]
    ctx["approval"].decided_at = datetime.now(timezone.utc)
    if decision == "APPROVED":
        ctx["db"].get(ReliefRequest, ctx["request_id"]).status = "APPROVED"

    db.flush()

    # Phase 3: Restore with a fresh checkpoint connection.
    with connect(
        connection_url,
        autocommit=True,
    ) as conn:

        actual_db = conn.execute(
            "SELECT current_database()"
        ).fetchone()[0]

        assert actual_db == "resqnet_test_db"

        restored_graph = workflow.compile(
            checkpointer=PostgresSaver(conn)
        )

        restored_state = restored_graph.get_state(config)

        assert restored_state.next == (
            "await_human_approval",
        )

        # This resume payload has no approval authority.
        # The graph must read the decision from PostgreSQL.
        result = restored_graph.invoke(
            Command(resume="UNTRUSTED_RESUME_SIGNAL"),
            config=config,
        )

        assert result["approval_decision"] == decision
        assert result["workflow_status"] == decision

        assert db.query(Allocation).filter_by(
            request_id=ctx["request_id"]
        ).count() == (1 if decision == "APPROVED" else 0)

        assert restored_graph.get_state(config).next == ()

        print(
            f"Database-verified workflow outcome: {decision}"
        )


def test_pending_workflow_cannot_be_approved_by_resume(
    approval_gate_context,
):
    """
    A fabricated resume signal cannot approve a workflow.

    PostgreSQL approval remains PENDING.
    No allocation is executed.
    """
    ctx = approval_gate_context

    url = engine.url.set(database="resqnet_test_db")

    assert url.database == "resqnet_test_db"

    connection_url = url.set(
        drivername="postgresql"
    ).render_as_string(hide_password=False)

    workflow_id = ctx["workflow_id"]

    config = {
        "configurable": {
            "thread_id": workflow_id,
        }
    }

    workflow = build_persistent_approval_workflow(
        db=ctx["db"],
        acting_user_id=ctx["coordinator_id"],
        expected_workflow_id=workflow_id,
    )

    state = {
        "workflow_id": workflow_id,
        "request_id": ctx["request_id"],
        "approval_request_id": ctx["approval"].id,
        "initiated_by_user_id": ctx["coordinator_id"],
        "approval_decision": "PENDING",
        "workflow_status": "ANALYZING",
    }

    # Start workflow and interrupt.
    with connect(connection_url, autocommit=True) as conn:
        assert conn.execute(
            "SELECT current_database()"
        ).fetchone()[0] == "resqnet_test_db"

        graph = workflow.compile(
            checkpointer=PostgresSaver(conn)
        )

        result = graph.invoke(state, config=config)

        assert "__interrupt__" in result
        assert graph.get_state(config).next == (
            "await_human_approval",
        )

    # Attempt to resume without a recorded human decision.
    with connect(connection_url, autocommit=True) as conn:
        assert conn.execute(
            "SELECT current_database()"
        ).fetchone()[0] == "resqnet_test_db"

        graph = workflow.compile(
            checkpointer=PostgresSaver(conn)
        )

        with pytest.raises(
            ValueError,
            match="Approval is still pending in PostgreSQL",
        ):
            graph.invoke(
                Command(resume="APPROVED"),
                config=config,
            )

        assert ctx["approval"].decision == "PENDING"

        # A failed resume must not complete the graph.
        assert graph.get_state(config).next == (
            "await_human_approval",
        )


def test_wrong_checkpoint_thread_rejected(
    approval_gate_context,
):
    """A checkpoint thread cannot impersonate another workflow."""
    ctx = approval_gate_context

    url = engine.url.set(database="resqnet_test_db")
    assert url.database == "resqnet_test_db"

    connection_url = url.set(
        drivername="postgresql"
    ).render_as_string(hide_password=False)

    workflow = build_persistent_approval_workflow(
        db=ctx["db"],
        acting_user_id=ctx["coordinator_id"],
        expected_workflow_id=ctx["workflow_id"],
    )

    state = {
        "workflow_id": ctx["workflow_id"],
        "request_id": ctx["request_id"],
        "approval_request_id": ctx["approval"].id,
        "initiated_by_user_id": ctx["coordinator_id"],
        "approval_decision": "PENDING",
        "workflow_status": "ANALYZING",
    }

    config = {
        "configurable": {
            "thread_id": f"wrong-thread-{uuid4().hex}",
        }
    }

    with connect(connection_url, autocommit=True) as conn:
        actual_db = conn.execute(
            "SELECT current_database()"
        ).fetchone()[0]

        assert actual_db == "resqnet_test_db"

        graph = workflow.compile(
            checkpointer=PostgresSaver(conn)
        )

        with pytest.raises(
            ValueError,
            match="Checkpoint thread identity mismatch",
        ):
            graph.invoke(state, config=config)

    assert ctx["approval"].decision == "PENDING"


def test_modified_approval_proposal_blocks_resume(
    approval_gate_context,
):
    """An altered proposal cannot complete a paused workflow."""
    ctx = approval_gate_context

    url = engine.url.set(database="resqnet_test_db")
    assert url.database == "resqnet_test_db"

    connection_url = url.set(
        drivername="postgresql"
    ).render_as_string(hide_password=False)

    workflow_id = ctx["workflow_id"]

    config = {
        "configurable": {
            "thread_id": workflow_id,
        }
    }

    state = {
        "workflow_id": workflow_id,
        "request_id": ctx["request_id"],
        "approval_request_id": ctx["approval"].id,
        "initiated_by_user_id": ctx["coordinator_id"],
        "approval_decision": "PENDING",
        "workflow_status": "ANALYZING",
    }

    workflow = build_persistent_approval_workflow(
        db=ctx["db"],
        acting_user_id=ctx["coordinator_id"],
        expected_workflow_id=workflow_id,
    )

    # Start the workflow and persist its original proposal hash.
    with connect(connection_url, autocommit=True) as conn:
        assert conn.execute(
            "SELECT current_database()"
        ).fetchone()[0] == "resqnet_test_db"

        graph = workflow.compile(
            checkpointer=PostgresSaver(conn)
        )

        result = graph.invoke(state, config=config)

        assert "__interrupt__" in result

        snapshot = graph.get_state(config)

        assert snapshot.next == ("await_human_approval",)
        original_hash = snapshot.values["proposal_sha256"]

        assert len(original_hash) == 64

    # Simulate a recorded human decision.
    ctx["approval"].decision = "APPROVED"
    ctx["approval"].approved_by = ctx["coordinator_id"]
    ctx["approval"].decided_at = datetime.now(timezone.utc)
    ctx["db"].get(ReliefRequest, ctx["request_id"]).status = "APPROVED"

    # Modify the approved proposal after the workflow paused.
    ctx["approval"].proposed_plan = {
        "shelter_id": None,
        "volunteer_id": None,
        "allocation_details": {
            "notes": "Altered allocation proposal"
        },
    }

    ctx["db"].flush()

    # A new checkpoint connection must detect the changed plan.
    with connect(connection_url, autocommit=True) as conn:
        assert conn.execute(
            "SELECT current_database()"
        ).fetchone()[0] == "resqnet_test_db"

        graph = workflow.compile(
            checkpointer=PostgresSaver(conn)
        )

        with pytest.raises(
            ValueError,
            match="Approval proposal changed during workflow",
        ):
            graph.invoke(
                Command(resume="APPROVED"),
                config=config,
            )

        snapshot = graph.get_state(config)

        assert snapshot.next == ("await_human_approval",)
        assert snapshot.values["proposal_sha256"] == original_hash
        assert snapshot.values["workflow_status"] != "APPROVED"


def test_completed_workflow_cannot_resume_again(
    approval_gate_context,
):
    """Repeated resume must not execute a completed workflow."""
    ctx = approval_gate_context

    url = engine.url.set(database="resqnet_test_db")
    assert url.database == "resqnet_test_db"

    connection_url = url.set(
        drivername="postgresql"
    ).render_as_string(hide_password=False)

    workflow_id = ctx["workflow_id"]

    config = {
        "configurable": {
            "thread_id": workflow_id,
        }
    }

    state = {
        "workflow_id": workflow_id,
        "request_id": ctx["request_id"],
        "approval_request_id": ctx["approval"].id,
        "initiated_by_user_id": ctx["coordinator_id"],
        "approval_decision": "PENDING",
        "workflow_status": "ANALYZING",
    }

    workflow = build_persistent_approval_workflow(
        db=ctx["db"],
        acting_user_id=ctx["coordinator_id"],
        expected_workflow_id=workflow_id,
    )

    with connect(connection_url, autocommit=True) as conn:
        assert conn.execute(
            "SELECT current_database()"
        ).fetchone()[0] == "resqnet_test_db"

        graph = workflow.compile(
            checkpointer=PostgresSaver(conn)
        )

        result = graph.invoke(state, config=config)
        assert "__interrupt__" in result

    ctx["approval"].decision = "APPROVED"
    ctx["approval"].approved_by = ctx["coordinator_id"]
    ctx["approval"].decided_at = datetime.now(timezone.utc)
    ctx["db"].get(ReliefRequest, ctx["request_id"]).status = "APPROVED"
    ctx["db"].flush()

    with connect(connection_url, autocommit=True) as conn:
        assert conn.execute(
            "SELECT current_database()"
        ).fetchone()[0] == "resqnet_test_db"

        graph = workflow.compile(
            checkpointer=PostgresSaver(conn)
        )

        result = graph.invoke(
            Command(resume="UNTRUSTED_SIGNAL"),
            config=config,
        )

        assert result["workflow_status"] == "APPROVED"
        assert ctx["db"].query(Allocation).filter_by(
            request_id=ctx["request_id"]
        ).count() == 1
        assert graph.get_state(config).next == ()

        completed_checkpoint = graph.get_state(
            config
        ).config["configurable"]["checkpoint_id"]

        # Repeat a resume command on a completed graph.
        graph.invoke(
            Command(resume="APPROVED"),
            config=config,
        )

        snapshot = graph.get_state(config)

        assert snapshot.next == ()
        assert snapshot.values["workflow_status"] == "APPROVED"
        assert ctx["db"].query(Allocation).filter_by(
            request_id=ctx["request_id"]
        ).count() == 1

        # A completed graph must not advance to another node.
        assert (
            snapshot.config["configurable"]["checkpoint_id"]
            == completed_checkpoint
        )
