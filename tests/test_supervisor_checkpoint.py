
from uuid import uuid4

from psycopg import connect
from langgraph.graph import StateGraph, START, END
from langgraph.types import Command, interrupt
from langgraph.checkpoint.postgres import PostgresSaver

from app.database.database import engine
from app.schemas.supervisor_checkpoint import (
    SupervisorCheckpointState,
)


def build_test_graph():
    def request_approval(state: SupervisorCheckpointState):
        decision = interrupt({
            "request_id": state["request_id"],
            "message": "Human review required",
        })

        if decision == "REJECTED":
            return {
                "approval_decision": "REJECTED",
                "workflow_status": "REJECTED",
            }

        # No allocation is permitted in this test.
        # An arbitrary resume value cannot authorize approval.
        return {
            "approval_decision": "PENDING",
            "workflow_status": "AWAITING_APPROVAL",
        }

    workflow = StateGraph(SupervisorCheckpointState)
    workflow.add_node("approval_gate", request_approval)
    workflow.add_edge(START, "approval_gate")
    workflow.add_edge("approval_gate", END)

    return workflow


def test_checkpoint_interrupt_and_resume():
    url = engine.url.set(database="resqnet_test_db")

    assert url.database == "resqnet_test_db"

    connection_url = url.set(
        drivername="postgresql"
    ).render_as_string(hide_password=False)

    thread_id = f"resqnet-hitl-test-{uuid4().hex}"

    config = {
        "configurable": {
            "thread_id": thread_id,
        }
    }

    workflow = build_test_graph()

    # First connection: start and interrupt.
    with connect(connection_url, autocommit=True) as conn:
        actual_db = conn.execute(
            "SELECT current_database()"
        ).fetchone()[0]

        assert actual_db == "resqnet_test_db"

        graph = workflow.compile(
            checkpointer=PostgresSaver(conn)
        )

        result = graph.invoke(
            {
                "request_id": 1,
                "initiated_by_user_id": 1,
                "approval_decision": "PENDING",
                "workflow_status": "AWAITING_APPROVAL",
            },
            config=config,
        )

        assert "__interrupt__" in result
        assert graph.get_state(config).next == (
            "approval_gate",
        )

        print("Workflow interrupted successfully")

    # New connection: restore and reject.
    with connect(connection_url, autocommit=True) as conn:
        actual_db = conn.execute(
            "SELECT current_database()"
        ).fetchone()[0]

        assert actual_db == "resqnet_test_db"

        graph = workflow.compile(
            checkpointer=PostgresSaver(conn)
        )

        snapshot = graph.get_state(config)

        assert snapshot.next == ("approval_gate",)

        result = graph.invoke(
            Command(resume="REJECTED"),
            config=config,
        )

        assert result["approval_decision"] == "REJECTED"
        assert result["workflow_status"] == "REJECTED"
        assert graph.get_state(config).next == ()

        print("Workflow resumed after reconnect")
        print("Rejected decision recorded in graph state")
