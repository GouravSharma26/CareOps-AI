"""Shift, ShiftRequirement, and ShiftAssignment ORM entities."""

from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ExcludeConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin, VersionMixin, utc_now

if TYPE_CHECKING:
    from app.models.agency import Agency
    from app.models.caregiver import Caregiver
    from app.models.client import Client
    from app.models.shift_event import ShiftEvent
    from app.models.skill import Skill


class Shift(UUIDPrimaryKeyMixin, TimestampMixin, VersionMixin, Base):
    """Scheduled home-care visit shift scoped to an agency and client."""

    __tablename__ = "shifts"
    __table_args__ = (
        ForeignKeyConstraint(
            ["client_id", "agency_id"],
            ["clients.id", "clients.agency_id"],
            ondelete="RESTRICT",
            name="fk_shifts_client_agency",
        ),
        UniqueConstraint("agency_id", "external_ref", name="uq_shifts_agency_external_ref"),
        UniqueConstraint("id", "agency_id", name="uq_shifts_id_agency"),
        CheckConstraint("end_at > start_at", name="shift_end_after_start"),
        CheckConstraint("required_staff_count >= 1", name="shift_required_staff_positive"),
        CheckConstraint(
            "status IN ("
            "'scheduled', 'uncovered', 'in_recovery', 'assigned', "
            "'completed', 'cancelled', 'archived'"
            ")",
            name="shift_status",
        ),
        CheckConstraint(
            "urgency IN ('low', 'medium', 'high', 'critical')",
            name="shift_urgency",
        ),
        Index("ix_shifts_agency_status_start", "agency_id", "status", "start_at"),
    )

    agency_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("agencies.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    client_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    external_ref: Mapped[str] = mapped_column(String(80), nullable=False)
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    timezone: Mapped[str] = mapped_column(
        String(64), nullable=False, default="America/New_York", server_default="America/New_York"
    )
    service_region: Mapped[str] = mapped_column(String(80), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="scheduled", server_default="scheduled"
    )
    urgency: Mapped[str] = mapped_column(
        String(32), nullable=False, default="medium", server_default="medium"
    )
    required_staff_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )

    agency: Mapped["Agency"] = relationship(back_populates="shifts", overlaps="client,shifts")
    client: Mapped["Client"] = relationship(
        back_populates="shifts",
        foreign_keys=[client_id],
        overlaps="agency,shifts",
    )
    requirements: Mapped[list["ShiftRequirement"]] = relationship(
        back_populates="shift",
        cascade="all, delete-orphan",
        overlaps="shift_requirements,skill",
    )
    assignments: Mapped[list["ShiftAssignment"]] = relationship(
        back_populates="shift",
        cascade="all, delete-orphan",
        overlaps="assignments,caregiver",
    )
    events: Mapped[list["ShiftEvent"]] = relationship(
        back_populates="shift",
        passive_deletes="all",
    )


class ShiftRequirement(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Skill requirement attached to a shift within an agency."""

    __tablename__ = "shift_requirements"
    __table_args__ = (
        ForeignKeyConstraint(
            ["shift_id", "agency_id"],
            ["shifts.id", "shifts.agency_id"],
            ondelete="CASCADE",
            name="fk_shift_requirements_shift_agency",
        ),
        ForeignKeyConstraint(
            ["skill_id", "agency_id"],
            ["skills.id", "skills.agency_id"],
            ondelete="RESTRICT",
            name="fk_shift_requirements_skill_agency",
        ),
        UniqueConstraint("shift_id", "skill_id", name="uq_shift_requirements_shift_skill"),
        CheckConstraint(
            "minimum_proficiency >= 1 AND minimum_proficiency <= 5",
            name="shift_requirement_proficiency",
        ),
        Index("ix_shift_requirements_agency_shift", "agency_id", "shift_id"),
    )

    agency_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("agencies.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    shift_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    skill_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    minimum_proficiency: Mapped[int] = mapped_column(
        Integer, nullable=False, default=2, server_default="2"
    )
    is_mandatory: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )

    shift: Mapped["Shift"] = relationship(
        back_populates="requirements",
        foreign_keys=[shift_id],
        overlaps="shift_requirements,skill",
    )
    skill: Mapped["Skill"] = relationship(
        back_populates="shift_requirements",
        foreign_keys=[skill_id],
        overlaps="requirements,shift",
    )


class ShiftAssignment(UUIDPrimaryKeyMixin, TimestampMixin, VersionMixin, Base):
    """Assignment linking a caregiver to a shift with PostgreSQL overlap prevention."""

    __tablename__ = "shift_assignments"
    __table_args__ = (
        ForeignKeyConstraint(
            ["shift_id", "agency_id"],
            ["shifts.id", "shifts.agency_id"],
            ondelete="CASCADE",
            name="fk_shift_assignments_shift_agency",
        ),
        ForeignKeyConstraint(
            ["caregiver_id", "agency_id"],
            ["caregivers.id", "caregivers.agency_id"],
            ondelete="RESTRICT",
            name="fk_shift_assignments_caregiver_agency",
        ),
        CheckConstraint(
            "assignment_end_at > assignment_start_at",
            name="assignment_end_after_start",
        ),
        CheckConstraint(
            "status IN ('proposed', 'confirmed', 'cancelled', 'completed', 'superseded')",
            name="assignment_status",
        ),
        Index("ix_shift_assignments_agency_shift", "agency_id", "shift_id", "status"),
        Index("ix_shift_assignments_agency_caregiver", "agency_id", "caregiver_id", "status"),
        Index(
            "uq_shift_assignments_active_pair",
            "shift_id",
            "caregiver_id",
            unique=True,
            postgresql_where=text("status IN ('proposed', 'confirmed')"),
        ),
        ExcludeConstraint(
            ("caregiver_id", "="),
            (text("tstzrange(assignment_start_at, assignment_end_at, '[)')"), "&&"),
            name="excl_caregiver_confirmed_overlap",
            using="gist",
            where=text("status IN ('confirmed', 'completed')"),
        ),
    )

    agency_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("agencies.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    shift_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    caregiver_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="proposed", server_default="proposed"
    )
    assignment_start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    assignment_end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    proposal_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    approved_by_actor: Mapped[str | None] = mapped_column(String(120), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    assigned_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now(),
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    shift: Mapped["Shift"] = relationship(
        back_populates="assignments",
        foreign_keys=[shift_id],
        overlaps="assignments,caregiver",
    )
    caregiver: Mapped["Caregiver"] = relationship(
        back_populates="assignments",
        foreign_keys=[caregiver_id],
        overlaps="assignments,shift",
    )
