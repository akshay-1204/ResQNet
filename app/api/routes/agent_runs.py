
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database.db import get_db
from app.models.models import AgentRun, ReliefRequest, User
from app.schemas.agent import AgentRunResponse
from app.core.dependencies import require_roles


router = APIRouter(
    prefix="/agent-runs",
    tags=["Agent Runs"]
)


# INTERNAL SERVICE FUNCTION 1:
# Create an agent execution record.
# The future LangGraph workflow will call this function.
def create_agent_run_record(
    db: Session,
    workflow_id: str,
    agent_name: str,
    request_id: int | None = None,
    input_data: Any | None = None
):
    if request_id is not None:
        relief_request = db.query(ReliefRequest).filter(
            ReliefRequest.id == request_id
        ).first()

        if not relief_request:
            raise ValueError("Relief request not found")

    agent_run = AgentRun(
        workflow_id=workflow_id,
        agent_name=agent_name,
        request_id=request_id,
        execution_status="RUNNING",
        input_data=input_data,
        started_at=datetime.now(timezone.utc)
    )

    db.add(agent_run)
    db.commit()
    db.refresh(agent_run)

    return agent_run


# INTERNAL SERVICE FUNCTION 2:
# Record the result when an agent finishes.
def complete_agent_run_record(
    db: Session,
    agent_run_id: int,
    output_data: Any | None = None,
    execution_status: str = "COMPLETED"
):
    allowed_statuses = [
        "COMPLETED",
        "FAILED"
    ]

    if execution_status not in allowed_statuses:
        raise ValueError(
            "Execution status must be COMPLETED or FAILED"
        )

    agent_run = db.query(AgentRun).filter(
        AgentRun.id == agent_run_id
    ).first()

    if not agent_run:
        raise ValueError("Agent run not found")

    if agent_run.execution_status != "RUNNING":
        raise ValueError(
            "Only running agent executions can be completed"
        )

    agent_run.execution_status = execution_status
    agent_run.output_data = output_data
    agent_run.completed_at = datetime.now(timezone.utc)

    db.commit()
    db.refresh(agent_run)

    return agent_run


# 1. Get all agent execution records
@router.get(
    "/",
    response_model=list[AgentRunResponse]
)
def get_all_agent_runs(
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    )
):
    return db.query(AgentRun).order_by(
        AgentRun.started_at.desc()
    ).all()


# 2. Get agent executions belonging to a workflow
@router.get(
    "/workflow/{workflow_id}",
    response_model=list[AgentRunResponse]
)
def get_agent_runs_by_workflow(
    workflow_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    )
):
    runs = db.query(AgentRun).filter(
        AgentRun.workflow_id == workflow_id
    ).order_by(
        AgentRun.started_at.asc()
    ).all()

    return runs


# 3. Get an agent execution by ID
@router.get(
    "/{agent_run_id}",
    response_model=AgentRunResponse
)
def get_agent_run(
    agent_run_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    )
):
    agent_run = db.query(AgentRun).filter(
        AgentRun.id == agent_run_id
    ).first()

    if not agent_run:
        raise HTTPException(
            status_code=404,
            detail="Agent execution record not found"
        )

    return agent_run


# 4. Get the status of an agent execution
@router.get(
    "/{agent_run_id}/status"
)
def get_agent_run_status(
    agent_run_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    )
):
    agent_run = db.query(AgentRun).filter(
        AgentRun.id == agent_run_id
    ).first()

    if not agent_run:
        raise HTTPException(
            status_code=404,
            detail="Agent execution record not found"
        )

    return {
        "agent_run_id": agent_run.id,
        "workflow_id": agent_run.workflow_id,
        "agent_name": agent_run.agent_name,
        "execution_status": agent_run.execution_status,
        "started_at": agent_run.started_at,
        "completed_at": agent_run.completed_at
    }
