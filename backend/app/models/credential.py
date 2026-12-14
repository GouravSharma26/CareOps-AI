"""Credential ORM entity with expiry and invalidation tracking."""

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
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin, VersionMixin

if TYPE_CHECKING:
    from app.models.caregiver import Caregiver


class Credential(UUIDPrimaryKeyMixin, TimestampMixin, VersionMixin, Base):
    """Caregiver compliance credential scoped to an agency."""

    __tablename__ = "credentials"
    __table_args__ = (
        ForeignKeyConstraint(
            ["caregiver_id", "agency_id"],
            ["caregivers.id", "caregivers.agency_id"],
            ondelete="CASCADE",
            name="fk_credentials_caregiver_agency",
        ),
        UniqueConstraint(
            "agency_id",
            "caregiver_id",
            "credential_type",
            "credential_number_synthetic",
            name="uq_credentials_agency_caregiver_type_num",
        ),
        CheckConstraint(
            "status IN ('valid', 'expired', 'revoked', 'invalid', 'pending_verification')",
            name="credential_status",
        ),
        CheckConstraint("expires_at > issued_at", name="credential_expires_after_issued"),
        Index("ix_credentials_agency_caregiver_status", "agency_id", "caregiver_id", "status"),
        Index("ix_credentials_agency_expires_at", "agency_id", "expires_at"),
    )

    agency_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("agencies.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    caregiver_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    credential_type: Mapped[str] = mapped_column(String(80), nullable=False)
    credential_number_synthetic: Mapped[str] = mapped_column(String(80), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="valid", server_default="valid"
    )
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    invalidated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    invalidation_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    verification_source: Mapped[str] = mapped_column(
        String(80),
        nullable=False,
        default="synthetic_registry",
        server_default="synthetic_registry",
    )

    caregiver: Mapped["Caregiver"] = relationship(
        back_populates="credentials",
        foreign_keys=[caregiver_id],
    )
