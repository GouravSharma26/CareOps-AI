"""Agency-scoped shift API routes including transactional cancellation and archival."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Body, Depends, Header, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.api.v1.auth.dependencies import get_current_principal, require_roles
from app.api.v1.common import PaginatedResponse, PaginationMeta
from app.api.v1.shifts.schemas import (
    ShiftArchiveRequest,
    ShiftAssignmentCreateRequest,
    ShiftAssignmentRead,
    ShiftCancelRequest,
    ShiftCancelResponse,
    ShiftCreateRequest,
    ShiftDetailRead,
    ShiftPatchRequest,
    ShiftRead,
)
from app.infrastructure.config import Settings, get_settings
from app.observability.logging import correlation_id_ctx
from app.repositories.workflow_repository import WorkflowRepository
from app.schemas.shift import (
    ShiftAssignmentCreate,
    ShiftCreate,
    ShiftEventRead,
    ShiftRequirementRead,
    ShiftStatus,
    ShiftUrgency,
)
from app.services.auth_service import AuthenticatedPrincipal
from app.services.cancellation_service import CancellationService
from app.services.errors import BadRequestError
from app.services.operational_service import OperationalService
from app.services.workflow_service import WorkflowService

router = APIRouter(prefix="/shifts", tags=["shifts"])


@router.get("", response_model=PaginatedResponse[ShiftRead])
def list_shifts(
    status_filter: ShiftStatus | None = Query(default=None, alias="status"),
    urgency: ShiftUrgency | None = Query(default=None),
    service_region: str | None = Query(default=None),
    client_id: UUID | None = Query(default=None),
    start_from: datetime | None = Query(default=None),
    start_to: datetime | None = Query(default=None),
    search: str | None = Query(default=None),
    sort_by: Literal["start_at", "created_at", "urgency", "status"] = Query(default="start_at"),
    sort_order: Literal["asc", "desc"] = Query(default="asc"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> PaginatedResponse[ShiftRead]:
    """List shifts strictly scoped to the caller's agency."""
    items, total = OperationalService(db).list_shifts(
        principal.agency_id,
        status=status_filter,
        urgency=urgency,
        service_region=service_region,
        client_id=client_id,
        start_from=start_from,
        start_to=start_to,
        search=search,
        sort_by=sort_by,
        sort_order=sort_order,
        limit=limit,
        offset=offset,
    )
    return PaginatedResponse[ShiftRead](
        items=[ShiftRead.model_validate(item) for item in items],
        pagination=PaginationMeta(total=total, limit=limit, offset=offset),
    )


@router.post("", response_model=ShiftRead, status_code=status.HTTP_201_CREATED)
def create_shift(
    payload: ShiftCreateRequest,
    principal: AuthenticatedPrincipal = Depends(require_roles("admin", "coordinator")),
    db: Session = Depends(get_db),
) -> ShiftRead:
    """Create a scheduled shift scoped to the caller's agency."""
    shift = OperationalService(db).create_shift(
        ShiftCreate(
            agency_id=principal.agency_id,
            client_id=payload.client_id,
            external_ref=payload.external_ref,
            start_at=payload.start_at,
            end_at=payload.end_at,
            timezone=payload.timezone,
            service_region=payload.service_region,
            status=payload.status,
            urgency=payload.urgency,
            required_staff_count=payload.required_staff_count,
        )
    )
    return ShiftRead.model_validate(shift)


@router.get("/{shift_id}", response_model=ShiftDetailRead)
def get_shift(
    shift_id: UUID,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> ShiftDetailRead:
    """Fetch an agency-scoped shift along with its requirements and assignments."""
    shift, requirements, assignments = OperationalService(db).get_shift_details(
        agency_id=principal.agency_id, shift_id=shift_id
    )
    base = ShiftRead.model_validate(shift).model_dump()
    return ShiftDetailRead(
        **base,
        requirements=[ShiftRequirementRead.model_validate(r) for r in requirements],
        assignments=[ShiftAssignmentRead.model_validate(a) for a in assignments],
    )


@router.patch("/{shift_id}", response_model=ShiftRead)
def patch_shift(
    shift_id: UUID,
    payload: ShiftPatchRequest,
    principal: AuthenticatedPrincipal = Depends(require_roles("admin", "coordinator")),
    db: Session = Depends(get_db),
) -> ShiftRead:
    """Update a shift with optimistic concurrency version verification."""
    shift = OperationalService(db).update_shift(
        agency_id=principal.agency_id,
        shift_id=shift_id,
        expected_version=payload.version,
        start_at=payload.start_at,
        end_at=payload.end_at,
        timezone=payload.timezone,
        service_region=payload.service_region,
        status=payload.status,
        urgency=payload.urgency,
        required_staff_count=payload.required_staff_count,
    )
    return ShiftRead.model_validate(shift)


@router.post(
    "/{shift_id}/assignments",
    response_model=ShiftAssignmentRead,
    status_code=status.HTTP_201_CREATED,
)
def create_shift_assignment(
    shift_id: UUID,
    payload: ShiftAssignmentCreateRequest,
    principal: AuthenticatedPrincipal = Depends(require_roles("admin", "coordinator")),
    db: Session = Depends(get_db),
) -> ShiftAssignmentRead:
    """Attach a caregiver assignment to a shift within the caller's agency."""
    assignment = OperationalService(db).create_shift_assignment(
        ShiftAssignmentCreate(
            agency_id=principal.agency_id,
            shift_id=shift_id,
            caregiver_id=payload.caregiver_id,
            status=payload.status,
            assignment_start_at=payload.assignment_start_at,
            assignment_end_at=payload.assignment_end_at,
            notes=payload.notes,
        )
    )
    return ShiftAssignmentRead.model_validate(assignment)


@router.post("/{shift_id}/cancel", response_model=ShiftCancelResponse)
def cancel_shift(
    shift_id: UUID,
    payload: ShiftCancelRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    principal: AuthenticatedPrincipal = Depends(require_roles("admin", "coordinator")),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> ShiftCancelResponse:
    """Record an idempotent caregiver or shift cancellation inside one transaction."""
    if idempotency_key is None or not idempotency_key.strip():
        raise BadRequestError("Idempotency-Key header is required")

    outcome = CancellationService(db).cancel_shift(
        agency_id=principal.agency_id,
        shift_id=shift_id,
        actor_id=f"user:{principal.user_id}",
        idempotency_key=idempotency_key,
        caregiver_id=payload.caregiver_id,
        reason=payload.reason,
        source=payload.source,
        cancel_entire_shift=payload.cancel_entire_shift,
        expected_version=payload.version,
        occurred_at=payload.occurred_at,
        correlation_id=correlation_id_ctx.get(),
    )

    workflow_id: UUID | None = None
    workflow_status: str | None = None
    recommendation_id: UUID | None = None
    event_uuid = UUID(str(outcome.event["id"]))
    if payload.trigger_recovery:
        if outcome.idempotent_replay:
            existing_wf = WorkflowRepository(db).get_by_trigger_event_id(
                agency_id=principal.agency_id,
                trigger_event_id=event_uuid,
            )
            if existing_wf is not None:
                workflow_id = existing_wf.id
                workflow_status = existing_wf.status
                recommendation_id = existing_wf.recommendation_id
        else:
            trace = WorkflowService(db, settings=settings).trigger_recovery_for_cancellation(
                agency_id=principal.agency_id,
                shift_id=shift_id,
                event_id=event_uuid,
                actor_id=f"user:{principal.user_id}",
                correlation_id=correlation_id_ctx.get(),
                reason=payload.reason,
            )
            workflow_id = trace.workflow.id
            workflow_status = trace.workflow.status
            recommendation_id = trace.workflow.recommendation_id

    return ShiftCancelResponse(
        event=ShiftEventRead.model_validate(outcome.event),
        shift_id=outcome.shift_id,
        shift_status=outcome.shift_status,
        shift_version=outcome.shift_version,
        cancelled_assignment_ids=outcome.cancelled_assignment_ids,
        idempotent_replay=outcome.idempotent_replay,
        workflow_id=workflow_id,
        workflow_status=workflow_status,
        recommendation_id=recommendation_id,
    )


@router.post("/{shift_id}/archive", response_model=ShiftRead)
def archive_shift(
    shift_id: UUID,
    payload: ShiftArchiveRequest | None = Body(default=None),
    principal: AuthenticatedPrincipal = Depends(require_roles("admin", "coordinator")),
    db: Session = Depends(get_db),
) -> ShiftRead:
    """Soft-archive a shift without deleting immutable historical event rows."""
    shift = OperationalService(db).archive_shift(
        agency_id=principal.agency_id,
        shift_id=shift_id,
        expected_version=payload.version if payload is not None else None,
    )
    return ShiftRead.model_validate(shift)
