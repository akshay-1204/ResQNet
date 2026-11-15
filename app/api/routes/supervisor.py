from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.database.db import get_db
from app.core.dependencies import require_roles
from app.models.models import ReliefRequest, User

from app.schemas.supervisor_agent import (
    SupervisorAgentInput,
    SupervisorAgentResult,
)

from app.ai.agents.supervisor_agent import (
    analyze_supervisor_request,
)


router = APIRouter(
    prefix="/ai/supervisor",
    tags=["AI Supervisor"],
)


@router.post(
    "/analyze",
    response_model=SupervisorAgentResult,
    status_code=status.HTTP_200_OK,
)
def analyze_relief_request(
    payload: SupervisorAgentInput,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    ),
):
    """
    Generate consolidated relief recommendations.

    This endpoint does not approve relief requests,
    create allocations, reserve resources, or send emails.

    Only authorized administrators and relief coordinators
    can invoke this workflow.
    """

    relief_request = db.get(
        ReliefRequest,
        payload.request_id,
    )

    if relief_request is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Relief request not found",
        )

    try:
        result = analyze_supervisor_request(
            db=db,
            request_id=payload.request_id,
            current_user=current_user,
            requested_quantities=payload.requested_quantities,
            policy_document_id=payload.policy_document_id,
            policy_question=payload.policy_question,
        )

        return result

    except PermissionError:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Supervisor access denied",
        )

    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Supervisor analysis could not be completed "
                   "with the supplied information",
        )
