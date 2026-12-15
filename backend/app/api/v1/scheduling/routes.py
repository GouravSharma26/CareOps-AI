"""Agency-scoped Scheduling Intelligence API routes (proposals only; no auto-assign)."""

from uuid import UUID

from fastapi import APIRouter, Body, Depends, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.api.v1.auth.dependencies import get_current_principal, require_roles
from app.api.v1.common import PaginatedResponse, PaginationMeta
from app.evaluation.scheduling_benchmark import (
    build_problems_from_agency_db,
    run_paired_benchmark,
)
from app.schemas.scheduling import (
    BatchOptimizeRequest,
    BatchOptimizeResponse,
    BenchmarkRunResponse,
    RecommendationGenerateRequest,
    SchedulingRecommendationRead,
    ShiftCandidatesResponse,
    ShiftCredentialRequirementCreateRequest,
    ShiftCredentialRequirementRead,
)
from app.services.auth_service import AuthenticatedPrincipal
from app.services.scheduling_service import SchedulingService

router = APIRouter(tags=["scheduling"])


@router.get("/shifts/{shift_id}/candidates", response_model=ShiftCandidatesResponse)
def get_shift_candidates(
    shift_id: UUID,
    include_ineligible: bool = Query(default=True),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> ShiftCandidatesResponse:
    """Retrieve and deterministically validate candidate caregivers for an agency shift."""
    return SchedulingService(db).inspect_shift_candidates(
        agency_id=principal.agency_id,
        shift_id=shift_id,
        include_ineligible=include_ineligible,
    )


@router.post(
    "/shifts/{shift_id}/credential-requirements",
    response_model=ShiftCredentialRequirementRead,
    status_code=status.HTTP_201_CREATED,
)
def add_shift_credential_requirement(
    shift_id: UUID,
    payload: ShiftCredentialRequirementCreateRequest,
    principal: AuthenticatedPrincipal = Depends(require_roles("admin", "coordinator")),
    db: Session = Depends(get_db),
) -> ShiftCredentialRequirementRead:
    """Attach an explicit mandatory or optional credential requirement to a shift."""
    row = SchedulingService(db).add_shift_credential_requirement(
        agency_id=principal.agency_id,
        shift_id=shift_id,
        credential_type=payload.credential_type,
        is_mandatory=payload.is_mandatory,
    )
    return ShiftCredentialRequirementRead.model_validate(row)


@router.post(
    "/shifts/{shift_id}/recommendations",
    response_model=SchedulingRecommendationRead,
    status_code=status.HTTP_201_CREATED,
)
def generate_shift_recommendation(
    shift_id: UUID,
    payload: RecommendationGenerateRequest | None = Body(default=None),
    principal: AuthenticatedPrincipal = Depends(require_roles("admin", "coordinator")),
    db: Session = Depends(get_db),
) -> SchedulingRecommendationRead:
    """Run deterministic compliance + solver and persist a proposal for coordinator review."""
    resolved = payload or RecommendationGenerateRequest()
    return SchedulingService(db).generate_shift_recommendation(
        agency_id=principal.agency_id,
        shift_id=shift_id,
        actor_id=f"user:{principal.user_id}",
        solver_mode=resolved.solver_mode,
        persist=resolved.persist,
    )


@router.get(
    "/shifts/{shift_id}/recommendations",
    response_model=PaginatedResponse[SchedulingRecommendationRead],
)
def list_shift_recommendations(
    shift_id: UUID,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> PaginatedResponse[SchedulingRecommendationRead]:
    """List persisted scheduling proposals for an agency-scoped shift."""
    items, total = SchedulingService(db).list_shift_recommendations(
        agency_id=principal.agency_id,
        shift_id=shift_id,
        limit=limit,
        offset=offset,
    )
    return PaginatedResponse[SchedulingRecommendationRead](
        items=[SchedulingRecommendationRead.model_validate(item) for item in items],
        pagination=PaginationMeta(total=total, limit=limit, offset=offset),
    )


@router.post("/scheduling/optimize-batch", response_model=BatchOptimizeResponse)
def optimize_agency_shifts_batch(
    payload: BatchOptimizeRequest | None = Body(default=None),
    principal: AuthenticatedPrincipal = Depends(require_roles("admin", "coordinator")),
    db: Session = Depends(get_db),
) -> BatchOptimizeResponse:
    """Jointly optimize uncovered agency shifts without confirming assignments automatically."""
    resolved = payload or BatchOptimizeRequest()
    return SchedulingService(db).optimize_batch(
        agency_id=principal.agency_id,
        actor_id=f"user:{principal.user_id}",
        shift_ids=resolved.shift_ids,
        solver_mode=resolved.solver_mode,
        persist=resolved.persist,
    )


@router.post("/scheduling/benchmark", response_model=BenchmarkRunResponse)
def run_agency_scheduling_benchmark(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> BenchmarkRunResponse:
    """Compare Greedy baseline against OR-Tools CP-SAT on open shifts in caller's agency."""
    problems, recall = build_problems_from_agency_db(session=db, agency_id=principal.agency_id)
    return run_paired_benchmark(
        problems=problems,
        dataset_name=f"agency:{principal.agency_id}",
        profile="agency_live_db",
        retrieval_recall=recall,
    )
