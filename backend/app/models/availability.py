"""CaregiverAvailability ORM entity."""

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


class CaregiverAvailability(UUIDPrimaryKeyMixin, TimestampMixin, VersionMixin, Base):
    """Timezone-aware availability window for a caregiver within an agency."""

    __tablename__ = "caregiver_availability"
    __table_args__ = (
        ForeignKeyConstraint(
            ["caregiver_id", "agency_id"],
            ["caregivers.id", "caregivers.agency_id"],
            ondelete="CASCADE",
            name="fk_caregiver_availability_caregiver_agency",
        ),
        UniqueConstraint(
            "agency_id",
            "caregiver_id",
            "start_at",
            "end_at",
            name="uq_availability_caregiver_window",
        ),
        CheckConstraint("end_at > start_at", name="availability_end_after_start"),
        CheckConstraint(
            "availability_status IN ('available', 'unavailable', 'preferred', 'tentative')",
            name="availability_status",
        ),
        Index(
            "ix_caregiver_availability_lookup",
            "agency_id",
            "caregiver_id",
            "start_at",
            "end_at",
        ),
    )

    agency_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("agencies.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    caregiver_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    availability_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="available", server_default="available"
    )
    source: Mapped[str] = mapped_column(
        String(64), nullable=False, default="synthetic_seed", server_default="synthetic_seed"
    )

    caregiver: Mapped["Caregiver"] = relationship(
        back_populates="availability_windows",
        foreign_keys=[caregiver_id],
    )
