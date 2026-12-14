"""Agency-scoped caregiver availability API routes."""

from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.api.v1.auth.dependencies import get_current_principal, require_roles
from app.api.v1.availability.schemas import (
    AvailabilityCreateRequest,
    AvailabilityPatchRequest,
    AvailabilityRead,
    AvailabilityStatus,
)
from app.api.v1.common import PaginatedResponse, PaginationMeta
from app.schemas.availability import AvailabilityCreate
from app.services.auth_service import AuthenticatedPrincipal
from app.services.operational_service import OperationalService

router = APIRouter(tags=["availability"])


@router.get(
    "/caregivers/{caregiver_id}/availability",
    response_model=PaginatedResponse[AvailabilityRead],
)
def list_caregiver_availability(
    caregiver_id: UUID,
    availability_status: AvailabilityStatus | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> PaginatedResponse[AvailabilityRead]:
    """List availability windows for an agency-scoped caregiver."""
    items, total = OperationalService(db).list_availability(
        agency_id=principal.agency_id,
        caregiver_id=caregiver_id,
        availability_status=availability_status,
        limit=limit,
        offset=offset,
    )
    return PaginatedResponse[AvailabilityRead](
        items=[AvailabilityRead.model_validate(item) for item in items],
        pagination=PaginationMeta(total=total, limit=limit, offset=offset),
    )


@router.post(
    "/caregivers/{caregiver_id}/availability",
    response_model=AvailabilityRead,
    status_code=status.HTTP_201_CREATED,
)
def create_caregiver_availability(
    caregiver_id: UUID,
    payload: AvailabilityCreateRequest,
    principal: AuthenticatedPrincipal = Depends(require_roles("admin", "coordinator")),
    db: Session = Depends(get_db),
) -> AvailabilityRead:
    """Create an availability window for an agency-scoped caregiver."""
    window = OperationalService(db).create_availability(
        AvailabilityCreate(
            agency_id=principal.agency_id,
            caregiver_id=caregiver_id,
            start_at=payload.start_at,
            end_at=payload.end_at,
            availability_status=payload.availability_status,
            source=payload.source,
        )
    )
    return AvailabilityRead.model_validate(window)


@router.patch("/availability/{availability_id}", response_model=AvailabilityRead)
def patch_availability(
    availability_id: UUID,
    payload: AvailabilityPatchRequest,
    principal: AuthenticatedPrincipal = Depends(require_roles("admin", "coordinator")),
    db: Session = Depends(get_db),
) -> AvailabilityRead:
    """Update an availability window with optimistic concurrency version checking."""
    window = OperationalService(db).update_availability(
        agency_id=principal.agency_id,
        availability_id=availability_id,
        expected_version=payload.version,
        start_at=payload.start_at,
        end_at=payload.end_at,
        availability_status=payload.availability_status,
        source=payload.source,
    )
    return AvailabilityRead.model_validate(window)
