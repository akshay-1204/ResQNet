
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from app.database.db import get_db
from app.models.models import Resource, Inventory, User
from app.schemas.resource import (
    ResourceCreate,
    ResourceUpdate,
    ResourceResponse
)
from app.core.dependencies import require_roles

router = APIRouter(
    prefix="/resources",
    tags=["Resources"]
)


# 1. Create a resource
@router.post(
    "/",
    response_model=ResourceResponse,
    status_code=status.HTTP_201_CREATED
)
def create_resource(
    payload: ResourceCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("ADMIN"))
):
    resource = Resource(**payload.model_dump())

    db.add(resource)
    db.commit()
    db.refresh(resource)

    return resource


# 2. Get all resources
@router.get(
    "/",
    response_model=list[ResourceResponse]
)
def get_all_resources(
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles(
            "ADMIN", "RELIEF_COORDINATOR", "ORGANIZATION",
            "VOLUNTEER", "CITIZEN", "SHELTER_MANAGER"
        )
    )
):
    return db.query(Resource).order_by(
        Resource.resource_name.asc()
    ).all()


# 3. Get resource by ID
@router.get(
    "/{resource_id}",
    response_model=ResourceResponse
)
def get_resource_by_id(
    resource_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles(
            "ADMIN", "RELIEF_COORDINATOR", "ORGANIZATION",
            "VOLUNTEER", "CITIZEN", "SHELTER_MANAGER"
        )
    )
):
    resource = db.query(Resource).filter(
        Resource.id == resource_id
    ).first()

    if not resource:
        raise HTTPException(
            status_code=404,
            detail="Resource not found"
        )

    return resource


# 4. Update resource
@router.put(
    "/{resource_id}",
    response_model=ResourceResponse
)
def update_resource(
    resource_id: int,
    payload: ResourceUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("ADMIN"))
):
    resource = db.query(Resource).filter(
        Resource.id == resource_id
    ).first()

    if not resource:
        raise HTTPException(
            status_code=404,
            detail="Resource not found"
        )

    update_data = payload.model_dump(
        exclude_unset=True,
        exclude_none=True
    )

    for field, value in update_data.items():
        setattr(resource, field, value)

    db.commit()
    db.refresh(resource)

    return resource


# 5. Delete resource
@router.delete("/{resource_id}")
def delete_resource(
    resource_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("ADMIN"))
):
    resource = db.query(Resource).filter(
        Resource.id == resource_id
    ).first()

    if not resource:
        raise HTTPException(
            status_code=404,
            detail="Resource not found"
        )

    # Preserve resources that are referenced by inventory records.
    existing_inventory = db.query(Inventory).filter(
        Inventory.resource_id == resource_id
    ).first()

    if existing_inventory:
        raise HTTPException(
            status_code=409,
            detail="Cannot delete a resource that has inventory records"
        )

    db.delete(resource)

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Resource cannot be deleted because it is referenced by another record"
        )

    return {"message": "Resource deleted successfully"}
