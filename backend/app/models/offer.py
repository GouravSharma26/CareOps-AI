"""SQLAlchemy ORM entities for Milestone 5 simulated offers and caregiver responses."""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import (
    Base,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    VersionMixin,
    utc_now,
)

OFFER_STATUS_VALUES = (
    "drafted",
    "sent_simulated",
    "accepted",
    "rejected",
    "conditional",
    "unclear",
    "expired",
    "cancelled",
)

CAREGIVER_RESPONSE_INTENT_VALUES = (
    "ACCEPT",
    "REJECT",
    "CONDITIONAL",
    "QUESTION",
    "UNCLEAR",
)


class Offer(UUIDPrimaryKeyMixin, TimestampMixin, VersionMixin, Base):
    """Simulated shift-recovery offer dispatched to a ranked eligible caregiver."""

    __tablename__ = "offers"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workflow_id", "agency_id"],
            ["workflows.id", "workflows.agency_id"],
            ondelete="RESTRICT",
            name="fk_offers_workflow_agency",
        ),
        ForeignKeyConstraint(
            ["shift_id", "agency_id"],
            ["shifts.id", "shifts.agency_id"],
            ondelete="RESTRICT",
            name="fk_offers_shift_agency",
        ),
        ForeignKeyConstraint(
            ["caregiver_id", "agency_id"],
            ["caregivers.id", "caregivers.agency_id"],
            ondelete="RESTRICT",
            name="fk_offers_caregiver_agency",
        ),
        ForeignKeyConstraint(
            ["recommendation_id", "agency_id"],
            ["scheduling_recommendations.id", "scheduling_recommendations.agency_id"],
            ondelete="RESTRICT",
            name="fk_offers_recommendation_agency",
        ),
        UniqueConstraint("id", "agency_id", name="uq_offers_id_agency"),
        UniqueConstraint("workflow_id", "attempt_number", name="uq_offers_workflow_attempt"),
        CheckConstraint("attempt_number >= 1", name="offers_attempt_positive"),
        CheckConstraint(
            "status IN ("
            "'drafted', 'sent_simulated', 'accepted', 'rejected', "
            "'conditional', 'unclear', 'expired', 'cancelled'"
            ")",
            name="offers_status",
        ),
        CheckConstraint("channel IN ('simulator')", name="offers_channel"),
        CheckConstraint(
            "expires_at IS NULL OR sent_at IS NULL OR expires_at > sent_at",
            name="offers_expires_after_sent",
        ),
        Index(
            "uq_offers_one_pending_per_workflow",
            "workflow_id",
            unique=True,
            postgresql_where=text("status IN ('drafted', 'sent_simulated')"),
            sqlite_where=text("status IN ('drafted', 'sent_simulated')"),
        ),
        Index(
            "uq_offers_one_accepted_per_workflow",
            "workflow_id",
            unique=True,
            postgresql_where=text("status = 'accepted'"),
            sqlite_where=text("status = 'accepted'"),
        ),
        Index("ix_offers_agency_workflow_attempt", "agency_id", "workflow_id", "attempt_number"),
        Index("ix_offers_agency_shift_caregiver", "agency_id", "shift_id", "caregiver_id"),
    )

    agency_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("agencies.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    workflow_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    shift_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    caregiver_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    recommendation_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    attempt_number: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="drafted", server_default="drafted"
    )
    channel: Mapped[str] = mapped_column(
        String(32), nullable=False, default="simulator", server_default="simulator"
    )
    message_draft: Mapped[str] = mapped_column(Text, nullable=False)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    response_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        nullable=False,
        default=dict,
        server_default="{}",
    )


class CaregiverResponse(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Classified simulated caregiver reply attached to a specific offer."""

    __tablename__ = "caregiver_responses"
    __table_args__ = (
        ForeignKeyConstraint(
            ["offer_id", "agency_id"],
            ["offers.id", "offers.agency_id"],
            ondelete="RESTRICT",
            name="fk_caregiver_responses_offer_agency",
        ),
        ForeignKeyConstraint(
            ["caregiver_id", "agency_id"],
            ["caregivers.id", "caregivers.agency_id"],
            ondelete="RESTRICT",
            name="fk_caregiver_responses_caregiver_agency",
        ),
        UniqueConstraint("offer_id", name="uq_caregiver_responses_offer_id"),
        CheckConstraint(
            "intent IN ('ACCEPT', 'REJECT', 'CONDITIONAL', 'QUESTION', 'UNCLEAR')",
            name="caregiver_responses_intent",
        ),
        CheckConstraint(
            "confidence >= 0.0 AND confidence <= 1.0",
            name="caregiver_responses_confidence_range",
        ),
        Index("ix_caregiver_responses_agency_received", "agency_id", "received_at"),
    )

    agency_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("agencies.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    offer_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    caregiver_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    raw_simulated_text: Mapped[str] = mapped_column(Text, nullable=False)
    intent: Mapped[str] = mapped_column(String(32), nullable=False)
    structured_payload: Mapped[dict[str, Any]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        nullable=False,
        default=dict,
        server_default="{}",
    )
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    model_provider: Mapped[str] = mapped_column(String(64), nullable=False)
    model_name: Mapped[str] = mapped_column(String(120), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(64), nullable=False)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
