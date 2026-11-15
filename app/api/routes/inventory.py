
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from app.database.db import get_db
from app.models.models import Inventory, Organization, Resource, User
from app.schemas.inventory import (
    InventoryCreate,
    InventoryUpdate,
    InventoryResponse
)
from app.core.dependencies import require_roles

router = APIRouter(
    prefix="/inventory",
    tags=["Inventory"]
)


# 1. Create an inventory record
@router.post(
    "/",
    response_model=InventoryResponse,
    status_code=status.HTTP_201_CREATED
)
def create_inventory(
    payload: InventoryCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("ADMIN"))
):
    # Check whether the organization exists.
    organization = db.query(Organization).filter(
        Organization.id == payload.organization_id
    ).first()

    if not organization:
        raise HTTPException(
            status_code=404,
            detail="Organization not found"
        )

    # Check whether the resource exists.
    resource = db.query(Resource).filter(
        Resource.id == payload.resource_id
    ).first()

    if not resource:
        raise HTTPException(
            status_code=404,
            detail="Resource not found"
        )

    # Prevent duplicate inventory records for the same
    # organization and resource.
    existing_inventory = db.query(Inventory).filter(
        Inventory.organization_id == payload.organization_id,
        Inventory.resource_id == payload.resource_id
    ).first()

    if existing_inventory:
        raise HTTPException(
            status_code=409,
            detail="Inventory record already exists for this organization and resource"
        )

    inventory = Inventory(**payload.model_dump())

    db.add(inventory)

    try:
        db.commit()
        db.refresh(inventory)
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Could not create inventory record. Check organization and resource references."
        )

    return inventory


# 2. Get all inventory records
@router.get(
    "/",
    response_model=list[InventoryResponse]
)
def get_all_inventory(
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    )
):
    return db.query(Inventory).all()


# 3. Get inventory records for an organization
@router.get(
    "/organization/{organization_id}",
    response_model=list[InventoryResponse]
)
def get_organization_inventory(
    organization_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    )
):
    organization = db.query(Organization).filter(
        Organization.id == organization_id
    ).first()

    if not organization:
        raise HTTPException(
            status_code=404,
            detail="Organization not found"
        )

    return db.query(Inventory).filter(
        Inventory.organization_id == organization_id
    ).all()


# 4. Get inventory records with available stock
@router.get(
    "/available",
    response_model=list[InventoryResponse]
)
def get_available_inventory(
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    )
):
    return db.query(Inventory).filter(
        Inventory.available_quantity > 0
    ).all()


# 5. Get inventory by ID
@router.get(
    "/{inventory_id}",
    response_model=InventoryResponse
)
def get_inventory_by_id(
    inventory_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    )
):
    inventory = db.query(Inventory).filter(
        Inventory.id == inventory_id
    ).first()

    if not inventory:
        raise HTTPException(
            status_code=404,
            detail="Inventory record not found"
        )

    return inventory


# 6. Update inventory quantities
@router.put(
    "/{inventory_id}",
    response_model=InventoryResponse
)
def update_inventory(
    inventory_id: int,
    payload: InventoryUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("ADMIN"))
):
    inventory = db.query(Inventory).filter(
        Inventory.id == inventory_id
    ).first()

    if not inventory:
        raise HTTPException(
            status_code=404,
            detail="Inventory record not found"
        )

    update_data = payload.model_dump(
        exclude_unset=True,
        exclude_none=True
    )

    for field, value in update_data.items():
        setattr(inventory, field, value)

    try:
        db.commit()
        db.refresh(inventory)
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=400,
            detail="Inventory quantities violate database constraints"
        )

    return inventory


# 7. Delete an inventory record
@router.delete("/{inventory_id}")
def delete_inventory(
    inventory_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("ADMIN"))
):
    inventory = db.query(Inventory).filter(
        Inventory.id == inventory_id
    ).first()

    if not inventory:
        raise HTTPException(
            status_code=404,
            detail="Inventory record not found"
        )

    db.delete(inventory)

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Inventory record cannot be deleted because it is referenced by another record"
        )

    return {"message": "Inventory record deleted successfully"}
