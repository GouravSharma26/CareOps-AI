"""ShiftEvent ORM entity with immutable history and duplicate cancellation guards."""

from datetime import datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, UUIDPrimaryKeyMixin, utc_now

if TYPE_CHECKING:
    from app.models.shift import Shift


class ShiftEvent(UUIDPrimaryKeyMixin, Base):
    """Immutable, append-only operational domain event attached to a shift.

    PostgreSQL triggers (`0003_enforce_append_only_shift_events`) reject all UPDATE
    and DELETE operations, while RESTRICT foreign keys preserve referenced entities.
    """

    __tablename__ = "shift_events"
    __table_args__ = (
        ForeignKeyConstraint(
            ["shift_id", "agency_id"],
            ["shifts.id", "shifts.agency_id"],
            ondelete="RESTRICT",
            name="fk_shift_events_shift_agency",
        ),
        ForeignKeyConstraint(
            ["caregiver_id", "agency_id"],
            ["caregivers.id", "caregivers.agency_id"],
            ondelete="RESTRICT",
            name="fk_shift_events_caregiver_agency",
        ),
        UniqueConstraint("id", "agency_id", name="uq_shift_events_id_agency"),
        UniqueConstraint(
            "agency_id",
            "source",
            "idempotency_key",
            name="uq_shift_events_agency_source_idempotency",
        ),
        CheckConstraint(
            "event_type IN ("
            "'shift_created', 'caregiver_cancellation', 'shift_uncovered', "
            "'assignment_proposed', 'assignment_confirmed', 'shift_cancelled'"
            ")",
            name="shift_event_type",
        ),
        Index("ix_shift_events_agency_shift_occurred", "agency_id", "shift_id", "occurred_at"),
        Index(
            "uq_shift_events_caregiver_cancellation_with_cg",
            "agency_id",
            "shift_id",
            "caregiver_id",
            unique=True,
            postgresql_where=text(
                "event_type = 'caregiver_cancellation' AND caregiver_id IS NOT NULL"
            ),
        ),
        Index(
            "uq_shift_events_caregiver_cancellation_no_cg",
            "agency_id",
            "shift_id",
            unique=True,
            postgresql_where=text("event_type = 'caregiver_cancellation' AND caregiver_id IS NULL"),
        ),
    )

    agency_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("agencies.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    shift_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    caregiver_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    source: Mapped[str] = mapped_column(String(64), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    actor_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    correlation_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    event_payload: Mapped[dict[str, Any]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        nullable=False,
        default=dict,
        server_default="{}",
    )
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now(),
    )

    shift: Mapped["Shift"] = relationship(back_populates="events", foreign_keys=[shift_id])
