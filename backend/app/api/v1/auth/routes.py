"""Authentication, session lifecycle, and admin user management routes."""

from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.api.v1.auth.dependencies import get_current_principal, require_roles
from app.api.v1.auth.schemas import (
    AuthenticatedUserRead,
    LoginRequest,
    LoginResponse,
    LogoutResponse,
    UserCreateRequest,
    UserRead,
    UserStatusUpdateRequest,
)
from app.api.v1.common import PaginatedResponse, PaginationMeta
from app.infrastructure.config import Settings, get_settings
from app.repositories.user_repository import UserRepository
from app.services.auth_service import AuthenticatedPrincipal, AuthService
from app.services.operational_service import OperationalService

router = APIRouter(prefix="/auth", tags=["auth"])
users_router = APIRouter(prefix="/users", tags=["users"])


@router.post("/login", response_model=LoginResponse)
def login(
    payload: LoginRequest,
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> LoginResponse:
    """Authenticate an agency user with email and password, creating a tracked session."""
    client_ip = request.client.host if request.client is not None else "unknown"
    auth_service = AuthService(db, settings)
    result = auth_service.login(
        email=payload.email,
        password=payload.password,
        client_ip=client_ip,
    )
    agency = OperationalService(db).get_my_agency(result.principal.agency_id)
    db.commit()
    return LoginResponse(
        access_token=result.access_token,
        expires_at=result.expires_at,
        user=AuthenticatedUserRead(
            id=result.principal.user_id,
            agency_id=result.principal.agency_id,
            agency_name=agency.name,
            agency_slug=agency.slug,
            email=result.principal.email,
            display_name=result.principal.display_name,
            role=result.principal.role,
            status="active",
            session_id=result.principal.session_id,
        ),
    )


@router.post("/logout", response_model=LogoutResponse)
def logout(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> LogoutResponse:
    """Revoke the caller's active database-backed session immediately."""
    AuthService(db, settings).logout(token_jti=principal.token_jti)
    db.commit()
    return LogoutResponse(revoked=True, session_id=principal.session_id)


@router.get("/me", response_model=AuthenticatedUserRead)
def read_me(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> AuthenticatedUserRead:
    """Return the currently authenticated user, agency scope, role, and active session."""
    agency = OperationalService(db).get_my_agency(principal.agency_id)
    return AuthenticatedUserRead(
        id=principal.user_id,
        agency_id=principal.agency_id,
        agency_name=agency.name,
        agency_slug=agency.slug,
        email=principal.email,
        display_name=principal.display_name,
        role=principal.role,
        status="active",
        session_id=principal.session_id,
    )


@users_router.get("", response_model=PaginatedResponse[UserRead])
def list_agency_users(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    principal: AuthenticatedPrincipal = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
) -> PaginatedResponse[UserRead]:
    """List users belonging to the authenticated administrator's agency."""
    repo = UserRepository(db)
    all_users = repo.list_for_agency(principal.agency_id)
    page = all_users[offset : offset + limit]
    return PaginatedResponse[UserRead](
        items=[UserRead.model_validate(item) for item in page],
        pagination=PaginationMeta(total=len(all_users), limit=limit, offset=offset),
    )


@users_router.post("", response_model=UserRead, status_code=status.HTTP_201_CREATED)
def create_agency_user(
    payload: UserCreateRequest,
    principal: AuthenticatedPrincipal = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> UserRead:
    """Provision a new user inside the authenticated administrator's agency."""
    user = AuthService(db, settings).create_user_in_agency(
        agency_id=principal.agency_id,
        email=payload.email,
        display_name=payload.display_name,
        role=payload.role,
        password=payload.password,
    )
    db.commit()
    db.refresh(user)
    return UserRead.model_validate(user)


@users_router.patch("/{user_id}", response_model=UserRead)
def update_agency_user_status(
    user_id: UUID,
    payload: UserStatusUpdateRequest,
    principal: AuthenticatedPrincipal = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> UserRead:
    """Activate or deactivate an agency user; deactivation revokes active sessions."""
    user = AuthService(db, settings).update_user_status(
        agency_id=principal.agency_id,
        user_id=user_id,
        status=payload.status,
        expected_version=payload.version,
    )
    db.commit()
    db.refresh(user)
    return UserRead.model_validate(user)
