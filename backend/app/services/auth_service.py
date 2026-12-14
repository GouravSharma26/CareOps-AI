"""Authentication, session management, and RBAC principal verification service."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID, uuid4

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.infrastructure.config import Settings
from app.infrastructure.security import (
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)
from app.models.base import utc_now
from app.models.user import User
from app.repositories.agency_repository import AgencyRepository
from app.repositories.user_repository import UserRepository
from app.services.errors import (
    ConflictError,
    NotFoundError,
    RateLimitedError,
    UnauthorizedError,
)
from app.services.rate_limit import SlidingWindowRateLimiter, get_login_rate_limiter

UserRole = Literal["admin", "coordinator", "researcher"]

# Constant precomputed hash used when an account does not exist to equalize verification timing.
_DUMMY_ARGON2_HASH = hash_password("careops-timing-pad-constant-secret-2026")


@dataclass(frozen=True)
class AuthenticatedPrincipal:
    """Verified caller identity, role, and authoritative agency membership."""

    user_id: UUID
    agency_id: UUID
    agency_name: str
    agency_timezone: str
    email: str
    display_name: str
    role: UserRole
    session_id: UUID
    token_jti: str


@dataclass(frozen=True)
class LoginResult:
    """Authenticated login result containing token and principal metadata."""

    access_token: str
    expires_at: datetime
    principal: AuthenticatedPrincipal


class AuthService:
    """Handles login, session creation/revocation, token validation, and admin user management."""

    def __init__(
        self,
        session: Session,
        settings: Settings,
        rate_limiter: SlidingWindowRateLimiter | None = None,
    ) -> None:
        self._session = session
        self._settings = settings
        self._users = UserRepository(session)
        self._agencies = AgencyRepository(session)
        self._rate_limiter = rate_limiter or get_login_rate_limiter()

    def login(
        self,
        *,
        email: str,
        password: str,
        client_ip: str = "unknown",
    ) -> LoginResult:
        """Authenticate credentials with Argon2id, create a DB session, and issue a JWT."""
        normalized_email = email.strip().lower()
        window = self._settings.auth_login_rate_limit_window_seconds
        allowed = self._rate_limiter.check_and_record_many(
            [
                (
                    f"login:ip:{client_ip}",
                    self._settings.auth_login_rate_limit_ip_max_attempts,
                    window,
                ),
                (
                    f"login:account:{normalized_email}",
                    self._settings.auth_login_rate_limit_account_max_attempts,
                    window,
                ),
                (
                    f"login:ip_account:{client_ip}:{normalized_email}",
                    self._settings.auth_login_rate_limit_max_attempts,
                    window,
                ),
            ],
            max_keys=self._settings.auth_rate_limit_max_keys,
        )
        if not allowed:
            raise RateLimitedError("Too many login attempts; please wait before retrying")

        user = self._users.get_by_email(normalized_email)
        target_hash = user.password_hash if user is not None else _DUMMY_ARGON2_HASH
        password_matches = verify_password(password, target_hash)
        if user is None or not password_matches or user.status != "active":
            raise UnauthorizedError("Invalid email or password")

        agency = self._agencies.get_by_id(user.agency_id)
        if agency is None or agency.status != "active":
            raise UnauthorizedError("Invalid email or password")

        now = utc_now()
        token_jti = uuid4().hex
        token, expires_at = create_access_token(
            user_id=user.id,
            agency_id=user.agency_id,
            role=user.role,
            token_jti=token_jti,
            settings=self._settings,
        )
        session_row = self._users.create_session(
            user_id=user.id,
            agency_id=user.agency_id,
            token_jti=token_jti,
            created_at=now,
            expires_at=expires_at,
        )
        session_row.last_used_at = now
        self._session.flush()

        principal = AuthenticatedPrincipal(
            user_id=user.id,
            agency_id=agency.id,
            agency_name=agency.name,
            agency_timezone=agency.timezone,
            email=user.email,
            display_name=user.display_name,
            role=user.role,  # type: ignore[arg-type]
            session_id=session_row.id,
            token_jti=token_jti,
        )
        return LoginResult(access_token=token, expires_at=expires_at, principal=principal)

    def authenticate_token(self, token: str) -> AuthenticatedPrincipal:
        """Verify JWT signature/expiry and validate active server-side session."""
        claims = decode_access_token(token, settings=self._settings)
        try:
            user_id = UUID(str(claims["sub"]))
            agency_id = UUID(str(claims["agency_id"]))
            token_jti = str(claims["jti"])
        except (ValueError, KeyError) as exc:
            raise UnauthorizedError("Malformed authentication token claims") from exc

        now = utc_now()
        session_row = self._users.get_session_by_jti(token_jti)
        if (
            session_row is None
            or session_row.user_id != user_id
            or session_row.agency_id != agency_id
        ):
            raise UnauthorizedError("Session is no longer valid")
        if session_row.revoked_at is not None:
            raise UnauthorizedError("Session has been revoked")
        if session_row.expires_at <= now:
            raise UnauthorizedError("Session has expired")

        user = self._users.get_by_id(agency_id=agency_id, user_id=user_id)
        if user is None or user.status != "active":
            raise UnauthorizedError("User account is inactive or missing")

        agency = self._agencies.get_by_id(agency_id)
        if agency is None or agency.status != "active":
            raise UnauthorizedError("Agency is inactive or missing")

        session_row.last_used_at = now
        self._session.flush()

        return AuthenticatedPrincipal(
            user_id=user.id,
            agency_id=agency.id,
            agency_name=agency.name,
            agency_timezone=agency.timezone,
            email=user.email,
            display_name=user.display_name,
            role=user.role,  # type: ignore[arg-type]
            session_id=session_row.id,
            token_jti=token_jti,
        )

    def logout(self, *, token_jti: str) -> None:
        """Revoke the caller's active session server-side."""
        self._users.revoke_session(token_jti, revoked_at=utc_now())

    def create_user_in_agency(
        self,
        *,
        agency_id: UUID,
        email: str,
        display_name: str,
        role: UserRole,
        password: str,
    ) -> User:
        """Create a new agency-scoped user (admin-only or CLI bootstrap)."""
        if self._users.get_by_email(email) is not None:
            raise ConflictError("A user with this email already exists")
        password_hash = hash_password(password)
        return self._users.create_user(
            agency_id=agency_id,
            email=email,
            display_name=display_name,
            role=role,
            password_hash=password_hash,
        )

    def update_user_status(
        self,
        *,
        agency_id: UUID,
        user_id: UUID,
        status: Literal["active", "inactive"],
        expected_version: int,
    ) -> User:
        """Activate or deactivate an agency user via atomic DB conditional version update."""
        existing = self._users.get_by_id(agency_id=agency_id, user_id=user_id)
        if existing is None:
            raise NotFoundError("User not found in agency")
        if existing.version != expected_version:
            raise ConflictError(
                f"Version conflict for user {user_id}: "
                f"expected {expected_version}, actual {existing.version}"
            )

        now = utc_now()
        stmt = (
            update(User)
            .where(
                User.id == user_id,
                User.agency_id == agency_id,
                User.version == expected_version,
            )
            .values(status=status, version=User.version + 1, updated_at=now)
            .returning(User)
        )
        updated = self._session.scalar(stmt, execution_options={"populate_existing": True})
        if updated is None:
            raise ConflictError(
                f"Version conflict for user {user_id}: expected {expected_version} "
                "was concurrently modified"
            )
        if status == "inactive":
            self._users.revoke_all_for_user(agency_id=agency_id, user_id=user_id, revoked_at=now)
        return updated
