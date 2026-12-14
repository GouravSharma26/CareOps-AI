"""Agency-scoped caregiver API routes."""

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.api.v1.auth.dependencies import get_current_principal, require_roles
from app.api.v1.caregivers.schemas import (
    CaregiverCreateRequest,
    CaregiverPatchRequest,
    CaregiverRead,
)
from app.api.v1.common import PaginatedResponse, PaginationMeta
from app.schemas.caregiver import CaregiverCreate, CaregiverStatus
from app.services.auth_service import AuthenticatedPrincipal
from app.services.operational_service import OperationalService

router = APIRouter(prefix="/caregivers", tags=["caregivers"])


@router.get("", response_model=PaginatedResponse[CaregiverRead])
def list_caregivers(
    status_filter: CaregiverStatus | None = Query(default=None, alias="status"),
    home_region: str | None = Query(default=None),
    search: str | None = Query(default=None),
    sort_by: Literal["synthetic_code", "display_name", "created_at", "home_region"] = Query(
        default="synthetic_code"
    ),
    sort_order: Literal["asc", "desc"] = Query(default="asc"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> PaginatedResponse[CaregiverRead]:
    """List caregivers belonging strictly to the caller's agency."""
    items, total = OperationalService(db).list_caregivers(
        principal.agency_id,
        status=status_filter,
        home_region=home_region,
        search=search,
        sort_by=sort_by,
        sort_order=sort_order,
        limit=limit,
        offset=offset,
    )
    return PaginatedResponse[CaregiverRead](
        items=[CaregiverRead.model_validate(item) for item in items],
        pagination=PaginationMeta(total=total, limit=limit, offset=offset),
    )


@router.post("", response_model=CaregiverRead, status_code=status.HTTP_201_CREATED)
def create_caregiver(
    payload: CaregiverCreateRequest,
    principal: AuthenticatedPrincipal = Depends(require_roles("admin", "coordinator")),
    db: Session = Depends(get_db),
) -> CaregiverRead:
    """Create a synthetic caregiver scoped to the caller's agency."""
    caregiver = OperationalService(db).create_caregiver(
        CaregiverCreate(
            agency_id=principal.agency_id,
            synthetic_code=payload.synthetic_code,
            display_name=payload.display_name,
            synthetic_phone=payload.synthetic_phone,
            status=payload.status,
            home_region=payload.home_region,
            max_weekly_minutes=payload.max_weekly_minutes,
        )
    )
    return CaregiverRead.model_validate(caregiver)


@router.get("/{caregiver_id}", response_model=CaregiverRead)
def get_caregiver(
    caregiver_id: UUID,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> CaregiverRead:
    """Fetch a caregiver strictly scoped to the caller's agency."""
    caregiver = OperationalService(db).get_caregiver(
        agency_id=principal.agency_id, caregiver_id=caregiver_id
    )
    return CaregiverRead.model_validate(caregiver)


@router.patch("/{caregiver_id}", response_model=CaregiverRead)
def patch_caregiver(
    caregiver_id: UUID,
    payload: CaregiverPatchRequest,
    principal: AuthenticatedPrincipal = Depends(require_roles("admin", "coordinator")),
    db: Session = Depends(get_db),
) -> CaregiverRead:
    """Update a caregiver with optimistic concurrency version checking."""
    caregiver = OperationalService(db).update_caregiver(
        agency_id=principal.agency_id,
        caregiver_id=caregiver_id,
        expected_version=payload.version,
        display_name=payload.display_name,
        synthetic_phone=payload.synthetic_phone,
        status=payload.status,
        home_region=payload.home_region,
        max_weekly_minutes=payload.max_weekly_minutes,
    )
    return CaregiverRead.model_validate(caregiver)
