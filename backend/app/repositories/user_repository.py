"""User and UserSession persistence repository."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import ColumnElement, func, select, update
from sqlalchemy.orm import Session

from app.models.user import User, UserSession


class UserRepository:
    """Data access for agency-scoped users and server-side JWT sessions."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def create_user(
        self,
        *,
        agency_id: UUID,
        email: str,
        display_name: str,
        role: str,
        password_hash: str,
        status: str = "active",
        entity_id: UUID | None = None,
    ) -> User:
        """Create an agency-scoped user with normalized email."""
        user = User(
            id=entity_id,
            agency_id=agency_id,
            email=email.strip().lower(),
            display_name=display_name.strip(),
            role=role,
            password_hash=password_hash,
            status=status,
        )
        self._session.add(user)
        self._session.flush()
        return user

    def get_by_email(self, email: str) -> User | None:
        """Look up a user by normalized lowercase email (used during login)."""
        stmt = select(User).where(User.email == email.strip().lower())
        return self._session.scalar(stmt)

    def get_by_id(self, *, agency_id: UUID, user_id: UUID) -> User | None:
        """Fetch a user strictly scoped to `agency_id`."""
        stmt = select(User).where(User.id == user_id, User.agency_id == agency_id)
        return self._session.scalar(stmt)

    def list_for_agency(self, agency_id: UUID, *, limit: int = 100, offset: int = 0) -> list[User]:
        """List users belonging to `agency_id`."""
        stmt = (
            select(User)
            .where(User.agency_id == agency_id)
            .order_by(User.email.asc(), User.id.asc())
            .limit(limit)
            .offset(offset)
        )
        return list(self._session.scalars(stmt))

    def list_and_count_for_agency(
        self,
        agency_id: UUID,
        *,
        status: str | None = None,
        role: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[User], int]:
        """Return paginated agency users and total match count via database queries."""
        filters: list[ColumnElement[bool]] = [User.agency_id == agency_id]
        if status is not None:
            filters.append(User.status == status)
        if role is not None:
            filters.append(User.role == role)

        total = int(
            self._session.scalar(select(func.count()).select_from(User).where(*filters)) or 0
        )
        stmt = (
            select(User)
            .where(*filters)
            .order_by(User.email.asc(), User.id.asc())
            .limit(limit)
            .offset(offset)
        )
        return list(self._session.scalars(stmt)), total

    def create_session(
        self,
        *,
        user_id: UUID,
        agency_id: UUID,
        token_jti: str,
        created_at: datetime,
        expires_at: datetime,
    ) -> UserSession:
        """Persist a new active user session."""
        session_row = UserSession(
            user_id=user_id,
            agency_id=agency_id,
            token_jti=token_jti,
            created_at=created_at,
            expires_at=expires_at,
        )
        self._session.add(session_row)
        self._session.flush()
        return session_row

    def get_session_by_jti(self, token_jti: str) -> UserSession | None:
        """Fetch a session record by unique JWT identifier (`jti`)."""
        stmt = select(UserSession).where(UserSession.token_jti == token_jti)
        return self._session.scalar(stmt)

    def revoke_session(self, token_jti: str, *, revoked_at: datetime) -> UserSession | None:
        """Revoke an active session by `token_jti`."""
        session_row = self.get_session_by_jti(token_jti)
        if session_row is None:
            return None
        if session_row.revoked_at is None:
            session_row.revoked_at = revoked_at
            self._session.flush()
        return session_row

    def revoke_all_for_user(self, *, agency_id: UUID, user_id: UUID, revoked_at: datetime) -> None:
        """Revoke all active sessions for a user inside `agency_id` in one SQL statement."""
        stmt = (
            update(UserSession)
            .where(
                UserSession.agency_id == agency_id,
                UserSession.user_id == user_id,
                UserSession.revoked_at.is_(None),
            )
            .values(revoked_at=revoked_at)
        )
        self._session.execute(stmt)
        self._session.flush()
