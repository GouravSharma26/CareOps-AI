"""Agency-scoped API routes for Milestone 4 LangGraph workflows and traces."""

from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.api.v1.auth.dependencies import get_current_principal, require_roles
from app.api.v1.common import PaginatedResponse, PaginationMeta
from app.infrastructure.config import Settings, get_settings
from app.observability.logging import correlation_id_ctx
from app.schemas.offer import DispatchOfferRequest, OfferDetailResponse, OfferRead
from app.schemas.workflow import (
    ShiftRecoveryStartRequest,
    WorkflowEventRead,
    WorkflowRunRead,
    WorkflowTraceResponse,
)
from app.services.auth_service import AuthenticatedPrincipal
from app.services.offer_service import OfferService
from app.services.workflow_service import WorkflowService

router = APIRouter(prefix="/workflows", tags=["workflows"])


@router.post(
    "/shift-recovery",
    response_model=WorkflowTraceResponse,
    status_code=status.HTTP_201_CREATED,
)
def start_shift_recovery_workflow(
    payload: ShiftRecoveryStartRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    principal: AuthenticatedPrincipal = Depends(require_roles("admin", "coordinator")),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> WorkflowTraceResponse:
    """Explicitly trigger an agency-scoped LangGraph Shift Recovery workflow."""
    return WorkflowService(db, settings=settings).start_shift_recovery(
        agency_id=principal.agency_id,
        shift_id=payload.shift_id,
        actor_id=f"user:{principal.user_id}",
        trigger_event_id=payload.trigger_event_id,
        idempotency_key=idempotency_key,
        correlation_id=correlation_id_ctx.get(),
        solver_mode=payload.solver_mode,
        use_llm_monitor=payload.use_llm_monitor,
        reason_hint=payload.reason,
    )


@router.get("", response_model=PaginatedResponse[WorkflowRunRead])
def list_workflows(
    workflow_status: str | None = Query(default=None, alias="status"),
    shift_id: UUID | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> PaginatedResponse[WorkflowRunRead]:
    """List paginated workflows scoped to the caller's agency."""
    items, total = WorkflowService(db, settings=settings).list_workflows(
        agency_id=principal.agency_id,
        status=workflow_status,
        shift_id=shift_id,
        limit=limit,
        offset=offset,
    )
    return PaginatedResponse[WorkflowRunRead](
        items=[WorkflowRunRead.model_validate(item) for item in items],
        pagination=PaginationMeta(total=total, limit=limit, offset=offset),
    )


@router.get("/{workflow_id}", response_model=WorkflowRunRead)
def get_workflow(
    workflow_id: UUID,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> WorkflowRunRead:
    """Fetch a single workflow run within caller agency scope."""
    wf = WorkflowService(db, settings=settings).get_workflow(
        agency_id=principal.agency_id,
        workflow_id=workflow_id,
    )
    return WorkflowRunRead.model_validate(wf)


@router.get("/{workflow_id}/trace", response_model=WorkflowTraceResponse)
def get_workflow_trace(
    workflow_id: UUID,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> WorkflowTraceResponse:
    """Fetch full workflow execution trace, agent records, events, & LangGraph checkpoint info."""
    return WorkflowService(db, settings=settings).get_workflow_trace(
        agency_id=principal.agency_id,
        workflow_id=workflow_id,
    )


@router.post("/{workflow_id}/resume", response_model=WorkflowTraceResponse)
def resume_workflow(
    workflow_id: UUID,
    principal: AuthenticatedPrincipal = Depends(require_roles("admin", "coordinator")),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> WorkflowTraceResponse:
    """Resume an interrupted agency workflow from its persisted PostgreSQL checkpoint."""
    return WorkflowService(db, settings=settings).resume_workflow(
        agency_id=principal.agency_id,
        workflow_id=workflow_id,
        actor_id=f"user:{principal.user_id}",
    )


@router.get("/{workflow_id}/events", response_model=PaginatedResponse[WorkflowEventRead])
def list_workflow_events(
    workflow_id: UUID,
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> PaginatedResponse[WorkflowEventRead]:
    """List chronological state transition events for an agency workflow."""
    items, total = WorkflowService(db, settings=settings).list_workflow_events(
        agency_id=principal.agency_id,
        workflow_id=workflow_id,
        limit=limit,
        offset=offset,
    )
    return PaginatedResponse[WorkflowEventRead](
        items=[WorkflowEventRead.model_validate(item) for item in items],
        pagination=PaginationMeta(total=total, limit=limit, offset=offset),
    )


@router.post(
    "/{workflow_id}/offers",
    response_model=OfferRead,
    status_code=status.HTTP_201_CREATED,
)
def dispatch_workflow_offer(
    workflow_id: UUID,
    payload: DispatchOfferRequest | None = None,
    principal: AuthenticatedPrincipal = Depends(require_roles("admin", "coordinator")),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> OfferRead:
    """Draft and dispatch a simulator-only offer to the top untried eligible candidate."""
    return OfferService(db, settings=settings).dispatch_offer(
        agency_id=principal.agency_id,
        workflow_id=workflow_id,
        payload=payload or DispatchOfferRequest(),
        actor_id=f"user:{principal.user_id}",
        correlation_id=correlation_id_ctx.get(),
    )


@router.get("/{workflow_id}/offers", response_model=list[OfferDetailResponse])
def list_workflow_offers(
    workflow_id: UUID,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> list[OfferDetailResponse]:
    """List simulated offers and caregiver replies for an agency workflow."""
    return OfferService(db, settings=settings).list_workflow_offers(
        agency_id=principal.agency_id,
        workflow_id=workflow_id,
    )
