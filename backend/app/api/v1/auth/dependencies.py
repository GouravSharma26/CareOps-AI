"""FastAPI dependencies for Bearer/cookie JWT auth, Origin/CSRF protection, and RBAC."""

from collections.abc import Callable
from urllib.parse import urlparse

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.infrastructure.config import Settings, get_settings
from app.infrastructure.security import verify_csrf_token
from app.services.auth_service import AuthenticatedPrincipal, AuthService
from app.services.errors import ForbiddenError, UnauthorizedError

_bearer_scheme = HTTPBearer(auto_error=False)
_UNSAFE_HTTP_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def _validate_mutation_origin(request: Request, settings: Settings) -> None:
    """Validate Origin (or Referer fallback) against configured trusted CORS origins."""
    trusted_origins = set(settings.cors_origin_list)
    raw_origin = request.headers.get("origin")
    if raw_origin is not None:
        normalized = raw_origin.strip().rstrip("/")
        if not normalized or normalized not in trusted_origins:
            raise ForbiddenError("Untrusted request origin")
        return

    raw_referer = request.headers.get("referer")
    if raw_referer is not None:
        parsed = urlparse(raw_referer.strip())
        referer_origin = f"{parsed.scheme}://{parsed.netloc}".rstrip("/")
        if not parsed.scheme or not parsed.netloc or referer_origin not in trusted_origins:
            raise ForbiddenError("Untrusted request origin")
        return

    if settings.app_env in {"staging", "production"}:
        raise ForbiddenError("Origin header is required for cookie-authenticated mutations")


def get_current_principal(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> AuthenticatedPrincipal:
    """Validate Bearer JWT or HttpOnly session cookie + Origin/CSRF and DB session state."""
    token: str | None = None
    used_cookie_auth = False

    if credentials is not None:
        if credentials.scheme.lower() != "bearer" or not credentials.credentials:
            raise UnauthorizedError("Authentication required")
        token = credentials.credentials
    else:
        cookie_token = request.cookies.get(settings.auth_session_cookie_name)
        if cookie_token:
            token = cookie_token
            used_cookie_auth = True

    if not token:
        raise UnauthorizedError("Authentication required")

    auth_service = AuthService(db, settings)
    principal = auth_service.authenticate_token(token)

    if used_cookie_auth and request.method.upper() in _UNSAFE_HTTP_METHODS:
        try:
            _validate_mutation_origin(request, settings)
        except ForbiddenError:
            db.rollback()
            raise

        header_csrf = request.headers.get(settings.auth_csrf_header_name)
        cookie_csrf = request.cookies.get(settings.auth_csrf_cookie_name)
        if not verify_csrf_token(
            header_token=header_csrf,
            cookie_token=cookie_csrf,
            token_jti=principal.token_jti,
            settings=settings,
        ):
            db.rollback()
            raise ForbiddenError("Missing or invalid CSRF token")

    db.commit()
    return principal


def require_roles(
    *allowed_roles: str,
) -> Callable[[AuthenticatedPrincipal], AuthenticatedPrincipal]:
    """Dependency factory enforcing RBAC against the authenticated user's role."""
    allowed = frozenset(allowed_roles)

    def _dependency(
        principal: AuthenticatedPrincipal = Depends(get_current_principal),
    ) -> AuthenticatedPrincipal:
        if principal.role not in allowed:
            raise ForbiddenError("Insufficient permissions for this operation")
        return principal

    return _dependency
