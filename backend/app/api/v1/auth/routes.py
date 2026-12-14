"""Authentication, HttpOnly/CSRF cookie lifecycle, and admin user management routes."""

from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response, status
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
    UserRole,
    UserStatus,
    UserStatusUpdateRequest,
)
from app.api.v1.common import PaginatedResponse, PaginationMeta
from app.infrastructure.config import Settings, get_settings
from app.infrastructure.security import create_csrf_token
from app.repositories.user_repository import UserRepository
from app.services.auth_service import AuthenticatedPrincipal, AuthService
from app.services.operational_service import OperationalService
from app.services.rate_limit import extract_client_ip

router = APIRouter(prefix="/auth", tags=["auth"])
users_router = APIRouter(prefix="/users", tags=["users"])


@router.post("/login", response_model=LoginResponse, response_model_exclude_none=True)
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> LoginResponse:
    """Authenticate an agency user, create a DB session, and set HttpOnly + CSRF cookies."""
    remote_host = request.client.host if request.client is not None else "unknown"
    client_ip = extract_client_ip(
        remote_host=remote_host,
        x_forwarded_for=request.headers.get("X-Forwarded-For"),
        settings=settings,
    )
    auth_service = AuthService(db, settings)
    result = auth_service.login(
        email=payload.email,
        password=payload.password,
        client_ip=client_ip,
    )
    agency = OperationalService(db).get_my_agency(result.principal.agency_id)
    db.commit()

    csrf_token = create_csrf_token(token_jti=result.principal.token_jti, settings=settings)
    has_browser_origin = request.headers.get("origin") is not None
    emit_bearer_token = payload.delivery_mode == "bearer" and not has_browser_origin

    if not emit_bearer_token:
        max_age_seconds = settings.auth_access_token_expire_minutes * 60
        response.set_cookie(
            key=settings.auth_session_cookie_name,
            value=result.access_token,
            max_age=max_age_seconds,
            path="/",
            httponly=True,
            secure=settings.resolved_cookie_secure,
            samesite=settings.resolved_cookie_samesite,
        )
        response.set_cookie(
            key=settings.auth_csrf_cookie_name,
            value=csrf_token,
            max_age=max_age_seconds,
            path="/",
            httponly=False,
            secure=settings.resolved_cookie_secure,
            samesite=settings.resolved_cookie_samesite,
        )

    return LoginResponse(
        access_token=result.access_token if emit_bearer_token else None,
        expires_at=result.expires_at,
        csrf_token=csrf_token,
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
            csrf_token=csrf_token,
        ),
    )


@router.post("/logout", response_model=LogoutResponse)
def logout(
    response: Response,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> LogoutResponse:
    """Revoke the caller's active database-backed session and clear browser auth cookies."""
    AuthService(db, settings).logout(token_jti=principal.token_jti)
    db.commit()
    response.delete_cookie(
        key=settings.auth_session_cookie_name,
        path="/",
        secure=settings.resolved_cookie_secure,
        samesite=settings.resolved_cookie_samesite,
    )
    response.delete_cookie(
        key=settings.auth_csrf_cookie_name,
        path="/",
        secure=settings.resolved_cookie_secure,
        samesite=settings.resolved_cookie_samesite,
    )
    return LogoutResponse(revoked=True, session_id=principal.session_id)


@router.get("/me", response_model=AuthenticatedUserRead)
def read_me(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> AuthenticatedUserRead:
    """Return the currently authenticated user, agency scope, role, session, and CSRF token."""
    agency = OperationalService(db).get_my_agency(principal.agency_id)
    csrf_token = create_csrf_token(token_jti=principal.token_jti, settings=settings)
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
        csrf_token=csrf_token,
    )


@users_router.get("", response_model=PaginatedResponse[UserRead])
def list_agency_users(
    status_filter: UserStatus | None = Query(default=None, alias="status"),
    role_filter: UserRole | None = Query(default=None, alias="role"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    principal: AuthenticatedPrincipal = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
) -> PaginatedResponse[UserRead]:
    """List paginated users belonging to the authenticated administrator's agency."""
    items, total = UserRepository(db).list_and_count_for_agency(
        principal.agency_id,
        status=status_filter,
        role=role_filter,
        limit=limit,
        offset=offset,
    )
    return PaginatedResponse[UserRead](
        items=[UserRead.model_validate(item) for item in items],
        pagination=PaginationMeta(total=total, limit=limit, offset=offset),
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
