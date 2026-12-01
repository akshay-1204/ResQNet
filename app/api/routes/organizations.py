
from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    status
)

from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from app.database.db import get_db
from app.models.models import Organization, OrganizationApplicant

from app.schemas.organization import (
    OrganizationCreate,
    OrganizationUpdate,
    OrganizationVerificationUpdate,
    OrganizationResponse
)

from app.core.dependencies import (
    get_current_user,
    require_roles
)


router = APIRouter(
    prefix="/organizations",
    tags=["Organizations"]
)


# 1. CREATE ORGANIZATION
@router.post(
    "/",
    response_model=OrganizationResponse,
    status_code=status.HTTP_201_CREATED
)
def create_organization(
    payload: OrganizationCreate,
    db: Session = Depends(get_db),
    current_user=Depends(
        require_roles("ADMIN", "ORGANIZATION")
    )
):

    if current_user.role.upper() == "ORGANIZATION":
        applicant = db.get(OrganizationApplicant, current_user.id)
        owned = db.get(Organization, applicant.organization_id) if applicant else None
        if not owned or owned.verification_status != "VERIFIED":
            raise HTTPException(status_code=403, detail="Verified organization account required")

    organization = Organization(
        **payload.model_dump()
    )

    try:
        db.add(organization)
        db.commit()
        db.refresh(organization)

    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Organization registration number already exists"
        )

    return organization


# 2. GET ALL ORGANIZATIONS
@router.get(
    "/",
    response_model=list[OrganizationResponse]
)
def get_organizations(
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):

    return db.query(Organization).all()


@router.get("/me", response_model=OrganizationResponse)
def get_my_organization(db: Session = Depends(get_db), current_user=Depends(require_roles("ORGANIZATION"))):
    applicant = db.get(OrganizationApplicant, current_user.id)
    organization = db.get(Organization, applicant.organization_id) if applicant else None
    if not organization:
        raise HTTPException(status_code=404, detail="Organization application not found")
    return organization


# 3. GET ORGANIZATION BY ID
@router.get(
    "/{organization_id}",
    response_model=OrganizationResponse
)
def get_organization(
    organization_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):

    organization = db.query(Organization).filter(
        Organization.id == organization_id
    ).first()

    if not organization:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Organization not found"
        )

    return organization


# 4. UPDATE ORGANIZATION
@router.put(
    "/{organization_id}",
    response_model=OrganizationResponse
)
def update_organization(
    organization_id: int,
    payload: OrganizationUpdate,
    db: Session = Depends(get_db),
    current_user=Depends(require_roles("ADMIN"))
):

    organization = db.query(Organization).filter(
        Organization.id == organization_id
    ).first()

    if not organization:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Organization not found"
        )

    update_data = payload.model_dump(
        exclude_unset=True,
        exclude_none=True
    )

    for field, value in update_data.items():
        setattr(organization, field, value)

    try:
        db.commit()
        db.refresh(organization)

    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Organization registration number already exists"
        )

    return organization


# 5. DELETE ORGANIZATION
@router.delete(
    "/{organization_id}",
    status_code=status.HTTP_200_OK
)
def delete_organization(
    organization_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_roles("ADMIN"))
):

    organization = db.query(Organization).filter(
        Organization.id == organization_id
    ).first()

    if not organization:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Organization not found"
        )

    db.delete(organization)
    db.commit()

    return {
        "message": "Organization deleted successfully"
    }


# 6. VERIFY ORGANIZATION
@router.patch(
    "/{organization_id}/verification",
    response_model=OrganizationResponse
)
def update_organization_verification(
    organization_id: int,
    payload: OrganizationVerificationUpdate,
    db: Session = Depends(get_db),
    current_user=Depends(require_roles("ADMIN"))
):

    organization = db.query(Organization).filter(
        Organization.id == organization_id
    ).first()

    if not organization:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Organization not found"
        )

    organization.verification_status = (
        payload.verification_status
    )

    db.commit()
    db.refresh(organization)

    return organization
