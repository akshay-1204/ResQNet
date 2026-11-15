from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database.db import get_db
from app.models.models import AuditLog, User
from app.schemas.audit import AuditLogResponse
from app.core.dependencies import require_roles


router = APIRouter(
    prefix="/audit-logs",
    tags=["Audit Logs"]
)


# INTERNAL SERVICE FUNCTION
# Other backend services call this after important actions.
def record_audit_log(
    db: Session,
    user_id: int,
    action: str,
    entity_type: str,
    entity_id: int | None = None,
    description: str | None = None
):
    audit_log = AuditLog(
        user_id=user_id,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        description=description
    )

    db.add(audit_log)

    # Flush sends the INSERT to the database within the
    # current transaction without committing it.
    db.flush()

    return audit_log


# 1. Get all audit logs
@router.get(
    "/",
    response_model=list[AuditLogResponse]
)
def get_all_audit_logs(
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN")
    )
):
    return db.query(AuditLog).order_by(
        AuditLog.created_at.desc()
    ).all()


# 2. Get audit logs for a particular user
@router.get(
    "/user/{user_id}",
    response_model=list[AuditLogResponse]
)
def get_user_audit_logs(
    user_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN")
    )
):
    user = db.query(User).filter(
        User.id == user_id
    ).first()

    if not user:
        raise HTTPException(
            status_code=404,
            detail="User not found"
        )

    return db.query(AuditLog).filter(
        AuditLog.user_id == user_id
    ).order_by(
        AuditLog.created_at.desc()
    ).all()


# 3. Get audit logs for a particular entity
@router.get(
    "/entity/{entity_type}/{entity_id}",
    response_model=list[AuditLogResponse]
)
def get_entity_audit_logs(
    entity_type: str,
    entity_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN")
    )
):
    return db.query(AuditLog).filter(
        AuditLog.entity_type == entity_type,
        AuditLog.entity_id == entity_id
    ).order_by(
        AuditLog.created_at.desc()
    ).all()


# 4. Get one audit log by ID
@router.get(
    "/{audit_id}",
    response_model=AuditLogResponse
)
def get_audit_log(
    audit_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN")
    )
):
    audit_log = db.query(AuditLog).filter(
        AuditLog.id == audit_id
    ).first()

    if not audit_log:
        raise HTTPException(
            status_code=404,
            detail="Audit log not found"
        )

    return audit_log