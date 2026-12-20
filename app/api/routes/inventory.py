
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from app.database.db import get_db
from app.models.models import Inventory, Organization, Resource, User, InventoryMovement
from app.models.models import OrganizationApplicant
from app.schemas.relief_operations import InventoryAdjustment
from app.services.relief_operations import organization_for_user, organization_operational_eligibility_blockers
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
    inventory.physical_quantity = payload.available_quantity + payload.reserved_quantity

    db.add(inventory)

    try:
        db.flush()
        if inventory.physical_quantity > 0:
            db.add(InventoryMovement(inventory_id=inventory.id, organization_id=inventory.organization_id,
                actor_user_id=current_user.id, movement_type="RECEIPT", quantity=inventory.physical_quantity,
                reason="Initial stock receipt", idempotency_key=f"initial:{inventory.organization_id}:{inventory.id}"))
        db.commit()
        db.refresh(inventory)
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Could not create inventory record. Check organization and resource references."
        )

    return inventory


@router.post("/me", status_code=status.HTTP_201_CREATED)
def create_my_inventory(payload: InventoryCreate, db: Session = Depends(get_db), current_user: User = Depends(require_roles("ORGANIZATION"))):
    organization = organization_for_user(db, current_user.id, verified=False)
    if not organization:
        raise HTTPException(status_code=404, detail="Organization application not found")
    blockers = organization_operational_eligibility_blockers(db, organization)
    if blockers:
        raise HTTPException(status_code=409, detail={
            "code": "ORGANIZATION_OPERATIONAL_ELIGIBILITY_INCOMPLETE", "missing": blockers,
        })
    if payload.organization_id != organization.id:
        raise HTTPException(status_code=403, detail="Inventory must belong to the authenticated organization")
    resource = db.get(Resource, payload.resource_id)
    if not resource:
        raise HTTPException(status_code=404, detail="Resource not found")
    row = Inventory(**payload.model_dump())
    row.physical_quantity = payload.available_quantity + payload.reserved_quantity
    db.add(row)
    try:
        db.flush()
        if row.physical_quantity:
            db.add(InventoryMovement(inventory_id=row.id, organization_id=organization.id, actor_user_id=current_user.id,
                movement_type="RECEIPT", quantity=row.physical_quantity, reason="Initial stock receipt",
                idempotency_key=f"initial:{organization.id}:{row.id}"))
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Inventory already exists for this organization and resource location")
    db.refresh(row)
    return row


@router.get("/me")
def get_my_inventory(db: Session = Depends(get_db), current_user: User = Depends(require_roles("ORGANIZATION"))):
    organization = organization_for_user(db, current_user.id)
    if not organization:
        raise HTTPException(status_code=404, detail="Organization application not found")
    return db.query(Inventory).filter_by(organization_id=organization.id).order_by(Inventory.id).all()


@router.post("/{inventory_id}/adjustments")
def adjust_inventory(inventory_id: int, payload: InventoryAdjustment, db: Session = Depends(get_db), current_user: User = Depends(require_roles("ADMIN", "ORGANIZATION"))):
    organization = None
    if current_user.role.upper() == "ORGANIZATION":
        organization = organization_for_user(db, current_user.id, verified=False)
        if not organization:
            raise HTTPException(status_code=404, detail="Organization application not found")
        blockers = organization_operational_eligibility_blockers(db, organization)
        if blockers:
            raise HTTPException(status_code=409, detail={
                "code": "ORGANIZATION_OPERATIONAL_ELIGIBILITY_INCOMPLETE", "missing": blockers,
            })
    query = db.query(Inventory).filter(Inventory.id == inventory_id)
    if organization:
        query = query.filter(Inventory.organization_id == organization.id)
    row = query.with_for_update().first()
    if not row:
        raise HTTPException(status_code=404, detail="Inventory record not found")
    org_id = row.organization_id
    existing = db.query(InventoryMovement).filter_by(organization_id=org_id, idempotency_key=payload.idempotency_key).first()
    if existing:
        expected_type = ("DAMAGED" if payload.adjustment_type == "DAMAGE" else
                         "ADJUSTMENT_IN" if payload.quantity_delta > 0 else "ADJUSTMENT_OUT")
        if existing.inventory_id == row.id and existing.reason == payload.reason and existing.movement_type == expected_type and existing.quantity == abs(payload.quantity_delta):
            return {"inventory_id": row.id, "physical_quantity": row.physical_quantity, "available_quantity": row.available_quantity, "movement_id": existing.id}
        raise HTTPException(status_code=409, detail="Idempotency key was used for a different adjustment")
    if payload.adjustment_type == "DAMAGE":
        damaged_quantity = payload.quantity_delta
        if row.available_quantity < damaged_quantity:
            raise HTTPException(status_code=409, detail="Damage quantity exceeds uncommitted available stock")
        row.available_quantity -= damaged_quantity
        row.damaged_quantity += damaged_quantity
        movement_type, movement_quantity = "DAMAGED", damaged_quantity
    else:
        if payload.quantity_delta < 0 and row.available_quantity < abs(payload.quantity_delta):
            raise HTTPException(status_code=409, detail="Adjustment cannot reduce stock already committed or unavailable")
        row.available_quantity += payload.quantity_delta
        row.physical_quantity += payload.quantity_delta
        movement_type = "ADJUSTMENT_IN" if payload.quantity_delta > 0 else "ADJUSTMENT_OUT"
        movement_quantity = abs(payload.quantity_delta)
    movement = InventoryMovement(inventory_id=row.id, organization_id=org_id, actor_user_id=current_user.id,
        movement_type=movement_type, quantity=movement_quantity,
        reason=payload.reason, idempotency_key=payload.idempotency_key)
    db.add(movement)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Inventory adjustment conflicts with a concurrent update")
    db.refresh(row)
    return {"inventory_id": row.id, "physical_quantity": row.physical_quantity, "available_quantity": row.available_quantity, "movement_id": movement.id}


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

    if current_user.role.upper() == "ORGANIZATION":
        organization = organization_for_user(db, current_user.id, verified=False)
        if not organization or inventory.organization_id != organization.id:
            raise HTTPException(status_code=404, detail="Inventory record not found")
        blockers = organization_operational_eligibility_blockers(db, organization)
        if blockers:
            raise HTTPException(status_code=409, detail={
                "code": "ORGANIZATION_OPERATIONAL_ELIGIBILITY_INCOMPLETE", "missing": blockers,
            })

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
    current_user: User = Depends(require_roles("ADMIN", "ORGANIZATION"))
):
    inventory = db.query(Inventory).filter(
        Inventory.id == inventory_id
    ).first()

    if not inventory:
        raise HTTPException(
            status_code=404,
            detail="Inventory record not found"
        )

    if current_user.role.upper() == "ORGANIZATION":
        organization = organization_for_user(db, current_user.id, verified=False)
        if not organization or inventory.organization_id != organization.id:
            raise HTTPException(status_code=404, detail="Inventory record not found")
        blockers = organization_operational_eligibility_blockers(db, organization)
        if blockers:
            raise HTTPException(status_code=409, detail={
                "code": "ORGANIZATION_OPERATIONAL_ELIGIBILITY_INCOMPLETE", "missing": blockers,
            })

    update_data = payload.model_dump(
        exclude_unset=True,
        exclude_none=True
    )

    if {"available_quantity", "reserved_quantity"} & set(update_data):
        raise HTTPException(status_code=409, detail="Inventory quantities must be changed through the audited adjustments endpoint")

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
