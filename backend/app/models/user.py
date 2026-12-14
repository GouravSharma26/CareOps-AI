"""User and UserSession ORM entities for agency-scoped RBAC authentication."""

from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin, VersionMixin, utc_now

if TYPE_CHECKING:
    from app.models.agency import Agency


class User(UUIDPrimaryKeyMixin, TimestampMixin, VersionMixin, Base):
    """Agency-scoped authenticated operator user (no public self-registration)."""

    __tablename__ = "users"
    __table_args__ = (
        UniqueConstraint("email", name="uq_users_email"),
        UniqueConstraint("id", "agency_id", name="uq_users_id_agency"),
        CheckConstraint("role IN ('admin', 'coordinator', 'researcher')", name="user_role"),
        CheckConstraint("status IN ('active', 'inactive')", name="user_status"),
        Index("ix_users_agency_role_status", "agency_id", "role", "status"),
    )

    agency_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("agencies.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    email: Mapped[str] = mapped_column(String(254), nullable=False)
    display_name: Mapped[str] = mapped_column(String(160), nullable=False)
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="active", server_default="active"
    )

    agency: Mapped["Agency"] = relationship()
    sessions: Mapped[list["UserSession"]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
        overlaps="user_sessions",
    )


class UserSession(UUIDPrimaryKeyMixin, Base):
    """Server-side tracked active JWT session supporting revocation and last-used auditing."""

    __tablename__ = "user_sessions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["user_id", "agency_id"],
            ["users.id", "users.agency_id"],
            ondelete="CASCADE",
            name="fk_user_sessions_user_agency",
        ),
        UniqueConstraint("token_jti", name="uq_user_sessions_token_jti"),
        CheckConstraint("expires_at > created_at", name="user_session_expires_after_created"),
        Index("ix_user_sessions_user_active", "user_id", "revoked_at", "expires_at"),
    )

    agency_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("agencies.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    user_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    token_jti: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now(),
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    user: Mapped["User"] = relationship(
        back_populates="sessions",
        foreign_keys=[user_id],
        overlaps="sessions",
    )
