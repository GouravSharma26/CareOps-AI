"""Agency-scoped API routes inspecting registered agents and their execution audit traces."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.api.v1.auth.dependencies import get_current_principal
from app.api.v1.common import PaginatedResponse, PaginationMeta
from app.infrastructure.config import Settings, get_settings
from app.schemas.workflow import AgentContractRead, AgentExecutionRead
from app.services.auth_service import AuthenticatedPrincipal
from app.services.workflow_service import WorkflowService

router = APIRouter(prefix="/agents", tags=["agents"])


@router.get("", response_model=list[AgentContractRead])
def list_agents(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> list[AgentContractRead]:
    """List registered Milestone 4 CareOps AI agents and their bounded contracts."""
    del principal
    return WorkflowService.list_agents()


@router.get("/{agent_id}/executions", response_model=PaginatedResponse[AgentExecutionRead])
def list_agent_executions(
    agent_id: str,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> PaginatedResponse[AgentExecutionRead]:
    """List paginated execution traces for a registered agent within caller agency scope."""
    items, total = WorkflowService(db, settings=settings).list_agent_executions(
        agency_id=principal.agency_id,
        agent_id=agent_id,
        limit=limit,
        offset=offset,
    )
    return PaginatedResponse[AgentExecutionRead](
        items=[AgentExecutionRead.model_validate(item) for item in items],
        pagination=PaginationMeta(total=total, limit=limit, offset=offset),
    )
