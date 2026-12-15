"""ORM entities for shift credential policies and persisted scheduling recommendations."""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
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
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin, utc_now


class ShiftCredentialRequirement(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Explicit credential type required for a specific shift within an agency."""

    __tablename__ = "shift_credential_requirements"
    __table_args__ = (
        ForeignKeyConstraint(
            ["shift_id", "agency_id"],
            ["shifts.id", "shifts.agency_id"],
            ondelete="CASCADE",
            name="fk_shift_cred_reqs_shift_agency",
        ),
        UniqueConstraint("shift_id", "credential_type", name="uq_shift_cred_req_shift_type"),
        Index("ix_shift_cred_reqs_agency_shift", "agency_id", "shift_id"),
    )

    agency_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("agencies.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    shift_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    credential_type: Mapped[str] = mapped_column(String(80), nullable=False)
    is_mandatory: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )


class SchedulingRecommendation(UUIDPrimaryKeyMixin, Base):
    """Persisted coordinator-reviewable scheduling proposal snapshot (no auto-assignment)."""

    __tablename__ = "scheduling_recommendations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["shift_id", "agency_id"],
            ["shifts.id", "shifts.agency_id"],
            ondelete="RESTRICT",
            name="fk_sched_rec_shift_agency",
        ),
        ForeignKeyConstraint(
            ["source_workflow_id", "agency_id"],
            ["workflows.id", "workflows.agency_id"],
            ondelete="RESTRICT",
            use_alter=True,
            name="fk_sched_recs_source_workflow_agency",
        ),
        UniqueConstraint("id", "agency_id", name="uq_sched_recs_id_agency"),
        CheckConstraint(
            "solver_mode IN ('ortools_cpsat', 'greedy_baseline')",
            name="sched_rec_solver_mode",
        ),
        CheckConstraint(
            "solver_termination_status IN "
            "('OPTIMAL', 'FEASIBLE', 'INFEASIBLE', 'UNKNOWN', 'MODEL_INVALID')",
            name="sched_rec_solver_termination",
        ),
        CheckConstraint(
            "coverage_outcome IN ('full', 'partial', 'uncovered')",
            name="sched_rec_coverage_outcome",
        ),
        CheckConstraint(
            "status IN "
            "('proposed', 'partial', 'uncovered', 'infeasible', 'superseded', 'reviewed')",
            name="sched_rec_status",
        ),
        CheckConstraint("required_slots >= 1", name="sched_rec_required_positive"),
        CheckConstraint(
            "filled_slots >= 0 AND filled_slots <= required_slots",
            name="sched_rec_filled_range",
        ),
        Index(
            "ix_sched_rec_agency_shift_created",
            "agency_id",
            "shift_id",
            "created_at",
        ),
        Index(
            "uq_sched_rec_one_active_per_shift",
            "shift_id",
            unique=True,
            postgresql_where=text("status IN ('proposed', 'partial', 'uncovered', 'infeasible')"),
            sqlite_where=text("status IN ('proposed', 'partial', 'uncovered', 'infeasible')"),
        ),
        Index(
            "uq_sched_rec_one_per_workflow",
            "source_workflow_id",
            unique=True,
            postgresql_where=text("source_workflow_id IS NOT NULL"),
            sqlite_where=text("source_workflow_id IS NOT NULL"),
        ),
    )

    agency_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("agencies.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    shift_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    batch_run_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True, index=True)
    source_workflow_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), nullable=True, index=True
    )
    solver_mode: Mapped[str] = mapped_column(String(32), nullable=False)
    solver_termination_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="OPTIMAL", server_default="OPTIMAL"
    )
    coverage_outcome: Mapped[str] = mapped_column(
        String(16), nullable=False, default="uncovered", server_default="uncovered"
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    shift_version_snapshot: Mapped[int] = mapped_column(Integer, nullable=False)
    credential_policy_hash: Mapped[str] = mapped_column(
        String(64), nullable=False, default="", server_default=""
    )
    scheduling_policy_fingerprint: Mapped[str] = mapped_column(
        String(64), nullable=False, default="", server_default=""
    )
    required_slots: Mapped[int] = mapped_column(Integer, nullable=False)
    filled_slots: Mapped[int] = mapped_column(Integer, nullable=False)
    objective_value: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    objective_breakdown_json: Mapped[dict[str, Any]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        nullable=False,
        default=dict,
        server_default="{}",
    )
    compliance_summary_json: Mapped[dict[str, Any]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        nullable=False,
        default=dict,
        server_default="{}",
    )
    recommendations_json: Mapped[dict[str, Any]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        nullable=False,
        default=dict,
        server_default="{}",
    )
    infeasibility_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    explanation_summary: Mapped[str] = mapped_column(Text, nullable=False)
    runtime_ms: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    created_by_actor: Mapped[str] = mapped_column(String(120), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now(),
    )
