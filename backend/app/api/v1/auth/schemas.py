"""Authentication and agency user management schemas."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.common import ORMBaseModel

UserRole = Literal["admin", "coordinator", "researcher"]
UserStatus = Literal["active", "inactive"]


class LoginRequest(BaseModel):
    """Credentials payload for password authentication."""

    email: str = Field(min_length=5, max_length=254)
    password: str = Field(min_length=1, max_length=256)
    delivery_mode: Literal["cookie", "bearer"] = "cookie"


class AuthenticatedUserRead(BaseModel):
    """Safe authenticated user view excluding password hashes and secrets."""

    id: UUID
    agency_id: UUID
    agency_name: str
    agency_slug: str
    email: str
    display_name: str
    role: UserRole
    status: str
    session_id: UUID
    csrf_token: str | None = None


class LoginResponse(BaseModel):
    """Session/CSRF context returned after login (JWT omitted for browser cookie logins)."""

    access_token: str | None = None
    token_type: Literal["bearer"] = "bearer"  # noqa: S105
    expires_at: datetime
    csrf_token: str
    user: AuthenticatedUserRead


class LogoutResponse(BaseModel):
    """Confirmation returned after session revocation."""

    revoked: bool = True
    session_id: UUID


class UserCreateRequest(BaseModel):
    """Admin-only payload to provision a user in the administrator's agency."""

    email: str = Field(min_length=5, max_length=254)
    display_name: str = Field(min_length=2, max_length=160)
    role: UserRole
    password: str = Field(min_length=12, max_length=256)


class UserStatusUpdateRequest(BaseModel):
    """Admin-only payload to activate or deactivate an agency user."""

    status: UserStatus
    version: int = Field(ge=1)


class UserRead(ORMBaseModel):
    """Serialized agency user account view."""

    id: UUID
    agency_id: UUID
    email: str
    display_name: str
    role: str
    status: str
    version: int
    created_at: datetime
    updated_at: datetime
