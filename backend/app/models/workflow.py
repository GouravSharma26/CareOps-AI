"""SQLAlchemy ORM entities for LangGraph workflow runs, tasks, events, and agent traces."""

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


class WorkflowRun(UUIDPrimaryKeyMixin, TimestampMixin, VersionMixin, Base):
    """Durable agency-scoped state record for a LangGraph workflow execution."""

    __tablename__ = "workflows"
    __table_args__ = (
        ForeignKeyConstraint(
            ["shift_id", "agency_id"],
            ["shifts.id", "shifts.agency_id"],
            ondelete="RESTRICT",
            name="fk_workflows_shift_agency",
        ),
        ForeignKeyConstraint(
            ["trigger_event_id", "agency_id"],
            ["shift_events.id", "shift_events.agency_id"],
            ondelete="RESTRICT",
            name="fk_workflows_trigger_event_agency",
        ),
        ForeignKeyConstraint(
            ["recommendation_id", "agency_id"],
            ["scheduling_recommendations.id", "scheduling_recommendations.agency_id"],
            ondelete="RESTRICT",
            name="fk_workflows_recommendation_agency",
        ),
        UniqueConstraint("id", "agency_id", name="uq_workflows_id_agency"),
        UniqueConstraint("thread_id", name="uq_workflows_thread_id"),
        CheckConstraint("workflow_type IN ('shift_recovery')", name="workflows_type"),
        CheckConstraint(
            "status IN ("
            "'received', 'inspecting', 'no_recovery_needed', 'matching', "
            "'validating', 'optimizing', 'proposal_ready', 'no_candidates', "
            "'infeasible', 'offer_drafted', 'offer_pending', 'clarification_pending', "
            "'response_received', 'approval_pending', 'all_offers_exhausted', "
            "'failed_retryable', 'failed_final', 'escalated', 'cancelled'"
            ")",
            name="workflows_status",
        ),
        Index("ix_workflows_agency_status_created", "agency_id", "status", "created_at"),
        Index("ix_workflows_agency_shift_created", "agency_id", "shift_id", "created_at"),
        Index(
            "uq_workflows_agency_type_idempotency",
            "agency_id",
            "workflow_type",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
            sqlite_where=text("idempotency_key IS NOT NULL"),
        ),
        Index(
            "uq_workflows_trigger_event",
            "agency_id",
            "workflow_type",
            "trigger_event_id",
            unique=True,
            postgresql_where=text("trigger_event_id IS NOT NULL"),
            sqlite_where=text("trigger_event_id IS NOT NULL"),
        ),
    )

    agency_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("agencies.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    shift_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    trigger_event_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        nullable=True,
        index=True,
    )
    recommendation_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        nullable=True,
        index=True,
    )
    workflow_type: Mapped[str] = mapped_column(
        String(48), nullable=False, default="shift_recovery", server_default="shift_recovery"
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="received", server_default="received"
    )
    current_node: Mapped[str] = mapped_column(
        String(64), nullable=False, default="received", server_default="received"
    )
    thread_id: Mapped[str] = mapped_column(String(160), nullable=False)
    idempotency_key: Mapped[str | None] = mapped_column(String(160), nullable=True)
    correlation_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    initiated_by: Mapped[str] = mapped_column(String(120), nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"),
        nullable=False,
        default=dict,
    )
    state_snapshot_json: Mapped[dict[str, Any]] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"),
        nullable=False,
        default=dict,
    )
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class WorkflowTask(UUIDPrimaryKeyMixin, Base):
    """Per-node execution attempt record with durable completion idempotency."""

    __tablename__ = "workflow_tasks"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workflow_id", "agency_id"],
            ["workflows.id", "workflows.agency_id"],
            ondelete="RESTRICT",
            name="fk_workflow_tasks_workflow_agency",
        ),
        UniqueConstraint("id", "agency_id", name="uq_workflow_tasks_id_agency"),
        UniqueConstraint(
            "workflow_id",
            "node_name",
            "attempt_count",
            name="uq_workflow_tasks_wf_node_attempt",
        ),
        CheckConstraint(
            "status IN ('running', 'completed', 'failed', 'skipped')",
            name="workflow_tasks_status",
        ),
        CheckConstraint("attempt_count >= 1", name="workflow_tasks_attempt_positive"),
        Index("ix_workflow_tasks_wf_started", "workflow_id", "started_at"),
        Index(
            "uq_workflow_tasks_one_completed_per_node",
            "workflow_id",
            "node_name",
            unique=True,
            postgresql_where=text("status = 'completed'"),
            sqlite_where=text("status = 'completed'"),
        ),
    )

    agency_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("agencies.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    workflow_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    node_name: Mapped[str] = mapped_column(String(64), nullable=False)
    agent_id: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    idempotency_key: Mapped[str] = mapped_column(String(200), nullable=False)
    input_ref: Mapped[str | None] = mapped_column(String(160), nullable=True)
    output_ref: Mapped[str | None] = mapped_column(String(160), nullable=True)
    result_json: Mapped[dict[str, Any] | None] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"),
        nullable=True,
    )
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_summary: Mapped[str | None] = mapped_column(String(500), nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class WorkflowOutbox(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Durable transactional recovery outbox linking cancellation events to workflows."""

    __tablename__ = "workflow_outbox"
    __table_args__ = (
        ForeignKeyConstraint(
            ["shift_id", "agency_id"],
            ["shifts.id", "shifts.agency_id"],
            ondelete="RESTRICT",
            name="fk_workflow_outbox_shift_agency",
        ),
        ForeignKeyConstraint(
            ["trigger_event_id", "agency_id"],
            ["shift_events.id", "shift_events.agency_id"],
            ondelete="RESTRICT",
            name="fk_workflow_outbox_event_agency",
        ),
        ForeignKeyConstraint(
            ["workflow_id", "agency_id"],
            ["workflows.id", "workflows.agency_id"],
            ondelete="RESTRICT",
            name="fk_workflow_outbox_workflow_agency",
        ),
        UniqueConstraint("trigger_event_id", name="uq_workflow_outbox_trigger_event"),
        UniqueConstraint(
            "agency_id",
            "workflow_type",
            "idempotency_key",
            name="uq_workflow_outbox_agency_key",
        ),
        CheckConstraint("workflow_type IN ('shift_recovery')", name="workflow_outbox_type"),
        CheckConstraint(
            "status IN ('pending', 'processing', 'completed', "
            "'no_recovery_needed', 'failed_retryable', 'cancelled')",
            name="workflow_outbox_status",
        ),
        CheckConstraint("attempt_count >= 0", name="workflow_outbox_attempt_nonneg"),
        Index("ix_workflow_outbox_agency_status", "agency_id", "status", "created_at"),
    )

    agency_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("agencies.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    shift_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    trigger_event_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    workflow_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True, index=True)
    workflow_type: Mapped[str] = mapped_column(
        String(48), nullable=False, default="shift_recovery", server_default="shift_recovery"
    )
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="pending", server_default="pending"
    )
    attempt_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    payload_json: Mapped[dict[str, Any]] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"),
        nullable=False,
        default=dict,
    )
    last_error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_error_message: Mapped[str | None] = mapped_column(String(500), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AgentExecution(UUIDPrimaryKeyMixin, Base):
    """Auditable trace of a bounded agent invocation without exposing secrets."""

    __tablename__ = "agent_executions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workflow_id", "agency_id"],
            ["workflows.id", "workflows.agency_id"],
            ondelete="RESTRICT",
            name="fk_agent_execs_workflow_agency",
        ),
        ForeignKeyConstraint(
            ["task_id", "agency_id"],
            ["workflow_tasks.id", "workflow_tasks.agency_id"],
            ondelete="RESTRICT",
            name="fk_agent_execs_task_agency",
        ),
        CheckConstraint(
            "status IN ('completed', 'skipped', 'failed')",
            name="agent_executions_status",
        ),
        CheckConstraint("latency_ms >= 0", name="agent_executions_latency_nonneg"),
        Index("ix_agent_execs_agency_agent_created", "agency_id", "agent_name", "created_at"),
        Index("ix_agent_execs_wf_created", "workflow_id", "created_at"),
    )

    agency_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("agencies.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    workflow_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    task_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    agent_name: Mapped[str] = mapped_column(String(64), nullable=False)
    agent_version: Mapped[str] = mapped_column(String(32), nullable=False)
    model_provider: Mapped[str] = mapped_column(String(32), nullable=False)
    model_name: Mapped[str] = mapped_column(String(120), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(64), nullable=False)
    input_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    output_json: Mapped[dict[str, Any]] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"),
        nullable=False,
        default=dict,
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    latency_ms: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    token_usage_json: Mapped[dict[str, Any]] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"),
        nullable=False,
        default=dict,
    )
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class WorkflowEvent(UUIDPrimaryKeyMixin, Base):
    """Chronological append-only workflow transition timeline for tracing and audit."""

    __tablename__ = "workflow_events"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workflow_id", "agency_id"],
            ["workflows.id", "workflows.agency_id"],
            ondelete="RESTRICT",
            name="fk_workflow_events_workflow_agency",
        ),
        UniqueConstraint("workflow_id", "sequence_no", name="uq_workflow_events_seq"),
        CheckConstraint("sequence_no >= 1", name="workflow_events_seq_positive"),
        Index("ix_workflow_events_wf_seq", "workflow_id", "sequence_no"),
    )

    agency_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("agencies.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    workflow_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    sequence_no: Mapped[int] = mapped_column(Integer, nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    from_state: Mapped[str | None] = mapped_column(String(32), nullable=True)
    to_state: Mapped[str] = mapped_column(String(32), nullable=False)
    node_name: Mapped[str] = mapped_column(String(64), nullable=False)
    summary: Mapped[str] = mapped_column(String(400), nullable=False)
    payload_json: Mapped[dict[str, Any]] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"),
        nullable=False,
        default=dict,
    )
    correlation_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
