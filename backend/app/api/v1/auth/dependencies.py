"""FastAPI dependencies for JWT session authentication and role-based access control."""

from collections.abc import Callable

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.infrastructure.config import Settings, get_settings
from app.services.auth_service import AuthenticatedPrincipal, AuthService
from app.services.errors import ForbiddenError, UnauthorizedError

_bearer_scheme = HTTPBearer(auto_error=False)


def get_current_principal(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> AuthenticatedPrincipal:
    """Validate Bearer JWT and server-side session state, returning the agency-scoped principal."""
    if credentials is None or credentials.scheme.lower() != "bearer" or not credentials.credentials:
        raise UnauthorizedError("Authentication required")

    auth_service = AuthService(db, settings)
    principal = auth_service.authenticate_token(credentials.credentials)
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
