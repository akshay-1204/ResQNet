
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.database.db import get_db
from app.models.models import ReliefRequest, User
from app.core.dependencies import require_roles
from app.schemas.location import LocationResult

from app.ai.workflows.location_workflow import (
    build_location_workflow,
)

from app.api.routes.agent_runs import (
    create_agent_run_record,
    complete_agent_run_record,
)


router = APIRouter(
    prefix="/location",
    tags=["Location Agent"],
)


@router.post(
    "/analyze/{request_id}",
    response_model=LocationResult,
)
def analyze_location(
    request_id: int,
    shelter_limit: int = Query(default=5, ge=1, le=50),
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    ),
):
    # Confirm the relief request exists.
    relief_request = db.get(ReliefRequest, request_id)

    if relief_request is None:
        raise HTTPException(
            status_code=404,
            detail="Relief request not found",
        )

    workflow_id = f"location-{uuid4().hex}"

    # Record only non-sensitive execution metadata.
    agent_run = create_agent_run_record(
        db=db,
        workflow_id=workflow_id,
        agent_name="LOCATION_AGENT",
        request_id=request_id,
        input_data=None,
    )

    try:
        workflow = build_location_workflow(db)

        state = workflow.invoke({
            "request_id": request_id,
            "shelter_limit": shelter_limit,
            "location_result": None,
        })

        result = LocationResult.model_validate(
            state["location_result"]
        )

        # Do not store GPS coordinates or shelter locations
        # in the agent execution log.
        complete_agent_run_record(
            db=db,
            agent_run_id=agent_run.id,
            output_data=None,
            execution_status="COMPLETED",
        )

        return result

    except Exception:
        # Attempt to record a failed execution.
        db.rollback()

        try:
            complete_agent_run_record(
                db=db,
                agent_run_id=agent_run.id,
                output_data=None,
                execution_status="FAILED",
            )
        except Exception:
            db.rollback()

        raise HTTPException(
            status_code=500,
            detail="Location analysis failed",
        )
