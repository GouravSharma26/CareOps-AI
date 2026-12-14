"""Agency-scoped read-only routes for append-only shift events."""

from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.api.v1.auth.dependencies import get_current_principal
from app.api.v1.common import PaginatedResponse, PaginationMeta
from app.api.v1.events.schemas import ShiftEventRead
from app.services.auth_service import AuthenticatedPrincipal
from app.services.operational_service import OperationalService

router = APIRouter(tags=["events"])


@router.get("/shifts/{shift_id}/events", response_model=PaginatedResponse[ShiftEventRead])
def list_shift_events(
    shift_id: UUID,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> PaginatedResponse[ShiftEventRead]:
    """List immutable shift events belonging to an agency-scoped shift."""
    items, total = OperationalService(db).list_shift_events(
        agency_id=principal.agency_id,
        shift_id=shift_id,
        limit=limit,
        offset=offset,
    )
    return PaginatedResponse[ShiftEventRead](
        items=[ShiftEventRead.model_validate(item) for item in items],
        pagination=PaginationMeta(total=total, limit=limit, offset=offset),
    )


@router.get("/events/{event_id}", response_model=ShiftEventRead)
def get_event(
    event_id: UUID,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> ShiftEventRead:
    """Fetch an immutable shift event scoped to the caller's agency."""
    event = OperationalService(db).get_event(agency_id=principal.agency_id, event_id=event_id)
    return ShiftEventRead.model_validate(event)
