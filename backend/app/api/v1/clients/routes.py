"""Agency-scoped client API routes."""

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.api.v1.auth.dependencies import get_current_principal, require_roles
from app.api.v1.clients.schemas import ClientCreateRequest, ClientPatchRequest, ClientRead
from app.api.v1.common import PaginatedResponse, PaginationMeta
from app.schemas.client import ClientCreate, ClientStatus
from app.services.auth_service import AuthenticatedPrincipal
from app.services.operational_service import OperationalService

router = APIRouter(prefix="/clients", tags=["clients"])


@router.get("", response_model=PaginatedResponse[ClientRead])
def list_clients(
    status_filter: ClientStatus | None = Query(default=None, alias="status"),
    service_region: str | None = Query(default=None),
    search: str | None = Query(default=None),
    sort_by: Literal["synthetic_code", "display_name", "created_at", "service_region"] = Query(
        default="synthetic_code"
    ),
    sort_order: Literal["asc", "desc"] = Query(default="asc"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> PaginatedResponse[ClientRead]:
    """List clients belonging strictly to the authenticated user's agency."""
    items, total = OperationalService(db).list_clients(
        principal.agency_id,
        status=status_filter,
        service_region=service_region,
        search=search,
        sort_by=sort_by,
        sort_order=sort_order,
        limit=limit,
        offset=offset,
    )
    return PaginatedResponse[ClientRead](
        items=[ClientRead.model_validate(item) for item in items],
        pagination=PaginationMeta(total=total, limit=limit, offset=offset),
    )


@router.post("", response_model=ClientRead, status_code=status.HTTP_201_CREATED)
def create_client(
    payload: ClientCreateRequest,
    principal: AuthenticatedPrincipal = Depends(require_roles("admin", "coordinator")),
    db: Session = Depends(get_db),
) -> ClientRead:
    """Create a synthetic client scoped to the caller's agency."""
    client = OperationalService(db).create_client(
        ClientCreate(
            agency_id=principal.agency_id,
            synthetic_code=payload.synthetic_code,
            display_name=payload.display_name,
            service_region=payload.service_region,
            service_address_synthetic=payload.service_address_synthetic,
            care_notes_category=payload.care_notes_category,
            status=payload.status,
        )
    )
    return ClientRead.model_validate(client)


@router.get("/{client_id}", response_model=ClientRead)
def get_client(
    client_id: UUID,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> ClientRead:
    """Fetch a client scoped to the caller's agency."""
    client = OperationalService(db).get_client(agency_id=principal.agency_id, client_id=client_id)
    return ClientRead.model_validate(client)


@router.patch("/{client_id}", response_model=ClientRead)
def patch_client(
    client_id: UUID,
    payload: ClientPatchRequest,
    principal: AuthenticatedPrincipal = Depends(require_roles("admin", "coordinator")),
    db: Session = Depends(get_db),
) -> ClientRead:
    """Update a client scoped to the caller's agency."""
    client = OperationalService(db).update_client(
        agency_id=principal.agency_id,
        client_id=client_id,
        display_name=payload.display_name,
        service_region=payload.service_region,
        service_address_synthetic=payload.service_address_synthetic,
        care_notes_category=payload.care_notes_category,
        status=payload.status,
    )
    return ClientRead.model_validate(client)
