"""Agency-scoped caregiver credential API routes."""

from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.api.v1.auth.dependencies import get_current_principal, require_roles
from app.api.v1.common import PaginatedResponse, PaginationMeta
from app.api.v1.credentials.schemas import (
    CredentialCreateRequest,
    CredentialRead,
    CredentialStatus,
)
from app.schemas.credential import CredentialCreate
from app.services.auth_service import AuthenticatedPrincipal
from app.services.operational_service import OperationalService

router = APIRouter(tags=["credentials"])


@router.get(
    "/caregivers/{caregiver_id}/credentials",
    response_model=PaginatedResponse[CredentialRead],
)
def list_caregiver_credentials(
    caregiver_id: UUID,
    status_filter: CredentialStatus | None = Query(default=None, alias="status"),
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> PaginatedResponse[CredentialRead]:
    """List credentials belonging to an agency-scoped caregiver."""
    items, total = OperationalService(db).list_credentials(
        agency_id=principal.agency_id,
        caregiver_id=caregiver_id,
        status=status_filter,
        limit=limit,
        offset=offset,
    )
    return PaginatedResponse[CredentialRead](
        items=[CredentialRead.model_validate(item) for item in items],
        pagination=PaginationMeta(total=total, limit=limit, offset=offset),
    )


@router.post(
    "/caregivers/{caregiver_id}/credentials",
    response_model=CredentialRead,
    status_code=status.HTTP_201_CREATED,
)
def create_caregiver_credential(
    caregiver_id: UUID,
    payload: CredentialCreateRequest,
    principal: AuthenticatedPrincipal = Depends(require_roles("admin", "coordinator")),
    db: Session = Depends(get_db),
) -> CredentialRead:
    """Create a credential for an agency-scoped caregiver."""
    credential = OperationalService(db).create_credential(
        CredentialCreate(
            agency_id=principal.agency_id,
            caregiver_id=caregiver_id,
            credential_type=payload.credential_type,
            credential_number_synthetic=payload.credential_number_synthetic,
            status=payload.status,
            issued_at=payload.issued_at,
            expires_at=payload.expires_at,
            invalidated_at=payload.invalidated_at,
            invalidation_reason=payload.invalidation_reason,
            verification_source=payload.verification_source,
        )
    )
    return CredentialRead.model_validate(credential)
