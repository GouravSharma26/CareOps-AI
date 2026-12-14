"""Agency-scoped skill catalog API routes."""

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.api.v1.auth.dependencies import get_current_principal, require_roles
from app.api.v1.common import PaginatedResponse, PaginationMeta
from app.api.v1.skills.schemas import SkillCreateRequest, SkillRead
from app.schemas.skill import SkillCreate
from app.services.auth_service import AuthenticatedPrincipal
from app.services.operational_service import OperationalService

router = APIRouter(prefix="/skills", tags=["skills"])


@router.get("", response_model=PaginatedResponse[SkillRead])
def list_skills(
    search: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> PaginatedResponse[SkillRead]:
    """List skill definitions scoped to the authenticated user's agency."""
    items, total = OperationalService(db).list_skills(
        principal.agency_id, search=search, limit=limit, offset=offset
    )
    return PaginatedResponse[SkillRead](
        items=[SkillRead.model_validate(item) for item in items],
        pagination=PaginationMeta(total=total, limit=limit, offset=offset),
    )


@router.post("", response_model=SkillRead, status_code=status.HTTP_201_CREATED)
def create_skill(
    payload: SkillCreateRequest,
    principal: AuthenticatedPrincipal = Depends(require_roles("admin", "coordinator")),
    db: Session = Depends(get_db),
) -> SkillRead:
    """Create a skill definition scoped to the caller's agency."""
    skill = OperationalService(db).create_skill(
        SkillCreate(
            agency_id=principal.agency_id,
            code=payload.code,
            name=payload.name,
            description=payload.description,
        )
    )
    return SkillRead.model_validate(skill)
