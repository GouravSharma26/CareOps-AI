"""Agency endpoints strictly scoped to the authenticated user's agency."""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.api.v1.agencies.schemas import (
    AgencyOperationalCounts,
    AgencyRead,
    AgencySummaryRead,
    AgencyUpdate,
)
from app.api.v1.auth.dependencies import get_current_principal, require_roles
from app.services.auth_service import AuthenticatedPrincipal
from app.services.operational_service import OperationalService

router = APIRouter(prefix="/agencies", tags=["agencies"])


@router.get("/me", response_model=AgencyRead)
def get_my_agency(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> AgencyRead:
    """Fetch the authenticated user's agency."""
    agency = OperationalService(db).get_my_agency(principal.agency_id)
    return AgencyRead.model_validate(agency)


@router.get("/me/summary", response_model=AgencySummaryRead)
def get_my_agency_summary(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> AgencySummaryRead:
    """Fetch the authenticated user's agency profile and live scoped record counts."""
    service = OperationalService(db)
    agency = service.get_my_agency(principal.agency_id)
    _, clients_total = service.list_clients(principal.agency_id, limit=1, offset=0)
    _, caregivers_total = service.list_caregivers(principal.agency_id, limit=1, offset=0)
    _, shifts_total = service.list_shifts(principal.agency_id, limit=1, offset=0)
    events_total = service.count_events_for_agency(principal.agency_id)
    return AgencySummaryRead(
        agency=AgencyRead.model_validate(agency),
        counts=AgencyOperationalCounts(
            clients=clients_total,
            caregivers=caregivers_total,
            shifts=shifts_total,
            events=events_total,
        ),
    )


@router.patch("/me", response_model=AgencyRead)
def update_my_agency(
    payload: AgencyUpdate,
    principal: AuthenticatedPrincipal = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
) -> AgencyRead:
    """Update allowed settings on the authenticated administrator's agency."""
    agency = OperationalService(db).update_my_agency(principal.agency_id, payload)
    return AgencyRead.model_validate(agency)
