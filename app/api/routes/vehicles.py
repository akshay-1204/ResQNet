
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from app.database.db import get_db
from app.models.models import Allocation, Vehicle, Volunteer, User, OrganizationApplicant, Organization
from app.schemas.vehicle import (
    VehicleCreate,
    VehicleUpdate,
    VehicleResponse
)
from app.core.dependencies import require_roles
from app.services.relief_operations import (
    organization_for_user,
    organization_operational_eligibility_blockers,
    volunteer_operational_eligibility_blockers,
)

router = APIRouter(
    prefix="/vehicles",
    tags=["Vehicles"]
)


def has_active_allocation(db: Session, vehicle_id: int) -> bool:
    """The approved allocation plan stores optional vehicle assignments as JSON."""
    return db.query(Allocation.id).filter(
        Allocation.status.in_(["APPROVED", "IN_PROGRESS"]),
        Allocation.allocation_details["vehicle_id"].as_string() == str(vehicle_id),
    ).first() is not None


# 1. Register a vehicle
@router.post(
    "/",
    response_model=VehicleResponse,
    status_code=status.HTTP_201_CREATED
)
def create_vehicle(
    payload: VehicleCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "VOLUNTEER", "ORGANIZATION")
    )
):
    vehicle_data = payload.model_dump()

    if current_user.role.upper() == "VOLUNTEER":
        # Link the vehicle to the logged-in volunteer.
        volunteer = db.query(Volunteer).filter(
            Volunteer.user_id == current_user.id
        ).first()

        if not volunteer:
            raise HTTPException(
                status_code=404,
                detail="Volunteer profile not found"
            )

        blockers = volunteer_operational_eligibility_blockers(db, volunteer)
        if blockers:
            raise HTTPException(status_code=409, detail={
                "code": "VOLUNTEER_OPERATIONAL_ELIGIBILITY_INCOMPLETE", "missing": blockers,
            })

        # Do not trust association IDs supplied by the client.
        vehicle_data["volunteer_id"] = volunteer.id
        vehicle_data["organization_id"] = None
    elif current_user.role.upper() == "ORGANIZATION":
        organization = organization_for_user(db, current_user.id, verified=False)
        if not organization:
            raise HTTPException(status_code=404, detail="Organization application not found")
        blockers = organization_operational_eligibility_blockers(db, organization)
        if blockers:
            raise HTTPException(status_code=409, detail={
                "code": "ORGANIZATION_OPERATIONAL_ELIGIBILITY_INCOMPLETE", "missing": blockers,
            })
        vehicle_data["organization_id"] = organization.id
        vehicle_data["volunteer_id"] = None
    elif bool(vehicle_data.get("organization_id")) == bool(vehicle_data.get("volunteer_id")):
        raise HTTPException(status_code=422, detail="Exactly one vehicle owner must be selected")

    vehicle = Vehicle(**vehicle_data)
    if current_user.role.upper() != "ADMIN":
        vehicle.availability_status = "UNAVAILABLE"
        vehicle.operational_status = "PENDING_VERIFICATION"
        vehicle.verification_status = "PENDING"

    try:
        db.add(vehicle)
        db.commit()
        db.refresh(vehicle)
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Vehicle registration number already exists or association is invalid"
        )

    return vehicle


@router.patch("/{vehicle_id}/verification", response_model=VehicleResponse)
def verify_vehicle(vehicle_id: int, verified: bool, operational_status: str = "OPERATIONAL", db: Session = Depends(get_db), current_user: User = Depends(require_roles("ADMIN"))):
    vehicle = db.query(Vehicle).filter_by(id=vehicle_id).with_for_update().first()
    if not vehicle:
        raise HTTPException(status_code=404, detail="Vehicle not found")
    if operational_status not in {"OPERATIONAL", "MAINTENANCE", "OUT_OF_SERVICE"}:
        raise HTTPException(status_code=422, detail="Invalid vehicle operational status")
    vehicle.verification_status = "VERIFIED" if verified else "REJECTED"
    vehicle.verified_by_id = current_user.id
    vehicle.verified_at = __import__("datetime").datetime.now(__import__("datetime").timezone.utc)
    vehicle.operational_status = operational_status
    vehicle.availability_status = "AVAILABLE" if verified and operational_status == "OPERATIONAL" else "UNAVAILABLE"
    db.commit()
    db.refresh(vehicle)
    return vehicle


# 2. Get all vehicles
@router.get(
    "/",
    response_model=list[VehicleResponse]
)
def get_all_vehicles(
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    )
):
    return db.query(Vehicle).all()


@router.get("/me", response_model=list[VehicleResponse])
def get_my_vehicles(db: Session = Depends(get_db), current_user: User = Depends(require_roles("VOLUNTEER", "ORGANIZATION"))):
    if current_user.role.upper() == "VOLUNTEER":
        volunteer = db.query(Volunteer).filter_by(user_id=current_user.id).first()
        return db.query(Vehicle).filter_by(volunteer_id=volunteer.id if volunteer else -1).all()
    organization = organization_for_user(db, current_user.id)
    return db.query(Vehicle).filter_by(organization_id=organization.id if organization else -1).all()


# 3. Get available vehicles
@router.get(
    "/available",
    response_model=list[VehicleResponse]
)
def get_available_vehicles(
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    )
):
    return db.query(Vehicle).filter(
        Vehicle.availability_status == "AVAILABLE"
    ).all()


# 4. Get vehicle by ID
@router.get(
    "/{vehicle_id}",
    response_model=VehicleResponse
)
def get_vehicle_by_id(
    vehicle_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    )
):
    vehicle = db.query(Vehicle).filter(
        Vehicle.id == vehicle_id
    ).first()

    if not vehicle:
        raise HTTPException(
            status_code=404,
            detail="Vehicle not found"
        )

    return vehicle


# 5. Update vehicle details (Admin only)
@router.put(
    "/{vehicle_id}",
    response_model=VehicleResponse
)
def update_vehicle(
    vehicle_id: int,
    payload: VehicleUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("ADMIN", "ORGANIZATION", "VOLUNTEER"))
):
    vehicle = db.query(Vehicle).filter(
        Vehicle.id == vehicle_id
    ).with_for_update().first()

    if not vehicle:
        raise HTTPException(
            status_code=404,
            detail="Vehicle not found"
        )

    if current_user.role.upper() == "ORGANIZATION":
        organization = organization_for_user(db, current_user.id)
        if not organization or vehicle.organization_id != organization.id:
            raise HTTPException(status_code=404, detail="Vehicle not found")
    if current_user.role.upper() == "VOLUNTEER":
        owner = db.query(Volunteer).filter_by(user_id=current_user.id).first()
        if not owner or vehicle.volunteer_id != owner.id:
            raise HTTPException(status_code=404, detail="Vehicle not found")

    if has_active_allocation(db, vehicle.id):
        raise HTTPException(status_code=409, detail="Vehicle is assigned to an active allocation")

    update_data = payload.model_dump(exclude_unset=True)

    update_data.pop("organization_id", None)
    update_data.pop("volunteer_id", None)
    update_data.pop("availability_status", None)
    if current_user.role.upper() != "ADMIN":
        update_data.pop("registration_number", None)

    for field, value in update_data.items():
        setattr(vehicle, field, value)

    try:
        db.commit()
        db.refresh(vehicle)
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Vehicle registration number already exists or association is invalid"
        )

    return vehicle


# 6. Update vehicle availability
@router.patch(
    "/{vehicle_id}/availability",
    response_model=VehicleResponse
)
def update_vehicle_availability(
    vehicle_id: int,
    payload: VehicleUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "VOLUNTEER", "ORGANIZATION")
    )
):
    if payload.availability_status is None:
        raise HTTPException(
            status_code=400,
            detail="availability_status is required"
        )

    vehicle = db.query(Vehicle).filter(
        Vehicle.id == vehicle_id
    ).with_for_update().first()

    if not vehicle:
        raise HTTPException(
            status_code=404,
            detail="Vehicle not found"
        )

    if current_user.role.upper() == "VOLUNTEER":
        volunteer = db.query(Volunteer).filter(
            Volunteer.user_id == current_user.id
        ).first()

        if not volunteer or vehicle.volunteer_id != volunteer.id:
            raise HTTPException(
                status_code=403,
                detail="You can update only your own vehicle's availability"
            )
    elif current_user.role.upper() == "ORGANIZATION":
        organization = organization_for_user(db, current_user.id)
        if not organization or vehicle.organization_id != organization.id:
            raise HTTPException(status_code=404, detail="Vehicle not found")
        if payload.availability_status == "AVAILABLE":
            blockers = organization_operational_eligibility_blockers(db, organization)
            if blockers:
                raise HTTPException(status_code=409, detail={
                    "code": "ORGANIZATION_OPERATIONAL_ELIGIBILITY_INCOMPLETE", "missing": blockers,
                })

    if current_user.role.upper() != "ADMIN" and payload.availability_status == "AVAILABLE" and (vehicle.verification_status != "VERIFIED" or vehicle.operational_status != "OPERATIONAL"):
        raise HTTPException(status_code=409, detail="Only administrator-verified operational vehicles can be made available")

    if has_active_allocation(db, vehicle.id) and payload.availability_status != "IN_USE":
        raise HTTPException(status_code=409, detail="Vehicle is assigned to an active allocation")
    vehicle.availability_status = payload.availability_status

    db.commit()
    db.refresh(vehicle)

    return vehicle


# 7. Delete vehicle (Admin only)
@router.delete("/{vehicle_id}")
def delete_vehicle(
    vehicle_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("ADMIN"))
):
    vehicle = db.query(Vehicle).filter(
        Vehicle.id == vehicle_id
    ).with_for_update().first()

    if not vehicle:
        raise HTTPException(
            status_code=404,
            detail="Vehicle not found"
        )

    if has_active_allocation(db, vehicle.id):
        raise HTTPException(status_code=409, detail="Vehicle is assigned to an active allocation")
    db.delete(vehicle)

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Vehicle cannot be deleted because it is referenced by another record"
        )

    return {"message": "Vehicle deleted successfully"}
