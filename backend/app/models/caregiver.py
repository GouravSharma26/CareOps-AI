"""Caregiver ORM entity."""

from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, String, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin, VersionMixin

if TYPE_CHECKING:
    from app.models.agency import Agency
    from app.models.availability import CaregiverAvailability
    from app.models.credential import Credential
    from app.models.shift import ShiftAssignment
    from app.models.skill import CaregiverSkill


class Caregiver(UUIDPrimaryKeyMixin, TimestampMixin, VersionMixin, Base):
    """Synthetic caregiver profile scoped to an agency."""

    __tablename__ = "caregivers"
    __table_args__ = (
        UniqueConstraint("agency_id", "synthetic_code", name="uq_caregivers_agency_code"),
        UniqueConstraint("id", "agency_id", name="uq_caregivers_id_agency"),
        CheckConstraint(
            "status IN ('active', 'inactive', 'on_leave')",
            name="caregiver_status",
        ),
        CheckConstraint(
            "max_weekly_minutes >= 0 AND max_weekly_minutes <= 10080",
            name="caregiver_max_weekly_minutes_range",
        ),
        Index("ix_caregivers_agency_status_region", "agency_id", "status", "home_region"),
    )

    agency_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("agencies.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    synthetic_code: Mapped[str] = mapped_column(String(64), nullable=False)
    display_name: Mapped[str] = mapped_column(String(160), nullable=False)
    synthetic_phone: Mapped[str] = mapped_column(String(40), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="active", server_default="active"
    )
    home_region: Mapped[str] = mapped_column(String(80), nullable=False)
    max_weekly_minutes: Mapped[int] = mapped_column(
        Integer, nullable=False, default=2400, server_default="2400"
    )

    agency: Mapped["Agency"] = relationship(back_populates="caregivers")
    skills: Mapped[list["CaregiverSkill"]] = relationship(
        back_populates="caregiver",
        cascade="all, delete-orphan",
        overlaps="caregiver_skills",
    )
    credentials: Mapped[list["Credential"]] = relationship(
        back_populates="caregiver",
        cascade="all, delete-orphan",
    )
    availability_windows: Mapped[list["CaregiverAvailability"]] = relationship(
        back_populates="caregiver",
        cascade="all, delete-orphan",
    )
    assignments: Mapped[list["ShiftAssignment"]] = relationship(
        back_populates="caregiver",
        overlaps="shift,assignments",
    )
