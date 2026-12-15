"""add_workflow_runs_and_agent_traces

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-15 14:25:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0008"
down_revision: str | Sequence[str] | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    json_type = sa.JSON().with_variant(JSONB(), "postgresql")

    op.create_table(
        "workflows",
        sa.Column("agency_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("shift_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("trigger_event_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("recommendation_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column(
            "workflow_type",
            sa.String(length=48),
            server_default="shift_recovery",
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.String(length=32),
            server_default="received",
            nullable=False,
        ),
        sa.Column(
            "current_node",
            sa.String(length=64),
            server_default="received",
            nullable=False,
        ),
        sa.Column("thread_id", sa.String(length=160), nullable=False),
        sa.Column("idempotency_key", sa.String(length=160), nullable=True),
        sa.Column("correlation_id", sa.String(length=120), nullable=True),
        sa.Column("initiated_by", sa.String(length=120), nullable=False),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("metadata_json", json_type, nullable=False),
        sa.Column("state_snapshot_json", json_type, nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.CheckConstraint(
            "workflow_type IN ('shift_recovery')", name=op.f("ck_workflows_workflows_type")
        ),
        sa.CheckConstraint(
            "status IN ("
            "'received', 'inspecting', 'no_recovery_needed', 'matching', "
            "'validating', 'optimizing', 'proposal_ready', 'no_candidates', "
            "'infeasible', 'failed_retryable', 'failed_final', 'escalated', 'cancelled'"
            ")",
            name=op.f("ck_workflows_workflows_status"),
        ),
        sa.ForeignKeyConstraint(
            ["agency_id"],
            ["agencies.id"],
            name=op.f("fk_workflows_agency_id_agencies"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["recommendation_id"],
            ["scheduling_recommendations.id"],
            name=op.f("fk_workflows_recommendation_id_scheduling_recommendations"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["shift_id", "agency_id"],
            ["shifts.id", "shifts.agency_id"],
            name="fk_workflows_shift_agency",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["trigger_event_id"],
            ["shift_events.id"],
            name=op.f("fk_workflows_trigger_event_id_shift_events"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workflows")),
        sa.UniqueConstraint("id", "agency_id", name="uq_workflows_id_agency"),
        sa.UniqueConstraint("thread_id", name="uq_workflows_thread_id"),
    )
    op.create_index(op.f("ix_workflows_agency_id"), "workflows", ["agency_id"], unique=False)
    op.create_index(
        "ix_workflows_agency_shift_created",
        "workflows",
        ["agency_id", "shift_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_workflows_agency_status_created",
        "workflows",
        ["agency_id", "status", "created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_workflows_recommendation_id"),
        "workflows",
        ["recommendation_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_workflows_trigger_event_id"),
        "workflows",
        ["trigger_event_id"],
        unique=False,
    )
    op.create_index(
        "uq_workflows_agency_type_idempotency",
        "workflows",
        ["agency_id", "workflow_type", "idempotency_key"],
        unique=True,
        postgresql_where=sa.text("idempotency_key IS NOT NULL"),
        sqlite_where=sa.text("idempotency_key IS NOT NULL"),
    )

    op.create_table(
        "workflow_tasks",
        sa.Column("agency_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("workflow_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("node_name", sa.String(length=64), nullable=False),
        sa.Column("agent_id", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("attempt_count", sa.Integer(), nullable=False),
        sa.Column("input_ref", sa.String(length=160), nullable=True),
        sa.Column("output_ref", sa.String(length=160), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.CheckConstraint(
            "attempt_count >= 1", name=op.f("ck_workflow_tasks_workflow_tasks_attempt_positive")
        ),
        sa.CheckConstraint(
            "status IN ('running', 'completed', 'failed', 'skipped')",
            name=op.f("ck_workflow_tasks_workflow_tasks_status"),
        ),
        sa.ForeignKeyConstraint(
            ["agency_id"],
            ["agencies.id"],
            name=op.f("fk_workflow_tasks_agency_id_agencies"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["workflow_id", "agency_id"],
            ["workflows.id", "workflows.agency_id"],
            name="fk_workflow_tasks_workflow_agency",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workflow_tasks")),
        sa.UniqueConstraint("id", "agency_id", name="uq_workflow_tasks_id_agency"),
    )
    op.create_index(
        op.f("ix_workflow_tasks_agency_id"),
        "workflow_tasks",
        ["agency_id"],
        unique=False,
    )
    op.create_index(
        "ix_workflow_tasks_wf_started",
        "workflow_tasks",
        ["workflow_id", "started_at"],
        unique=False,
    )

    op.create_table(
        "agent_executions",
        sa.Column("agency_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("workflow_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("task_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("agent_name", sa.String(length=64), nullable=False),
        sa.Column("agent_version", sa.String(length=32), nullable=False),
        sa.Column("model_provider", sa.String(length=32), nullable=False),
        sa.Column("model_name", sa.String(length=120), nullable=False),
        sa.Column("prompt_version", sa.String(length=64), nullable=False),
        sa.Column("input_hash", sa.String(length=64), nullable=False),
        sa.Column("output_json", json_type, nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("latency_ms", sa.Float(), nullable=False),
        sa.Column("token_usage_json", json_type, nullable=False),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.CheckConstraint(
            "latency_ms >= 0", name=op.f("ck_agent_executions_agent_executions_latency_nonneg")
        ),
        sa.CheckConstraint(
            "status IN ('completed', 'skipped', 'failed')",
            name=op.f("ck_agent_executions_agent_executions_status"),
        ),
        sa.ForeignKeyConstraint(
            ["agency_id"],
            ["agencies.id"],
            name=op.f("fk_agent_executions_agency_id_agencies"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["task_id", "agency_id"],
            ["workflow_tasks.id", "workflow_tasks.agency_id"],
            name="fk_agent_execs_task_agency",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["workflow_id", "agency_id"],
            ["workflows.id", "workflows.agency_id"],
            name="fk_agent_execs_workflow_agency",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_executions")),
    )
    op.create_index(
        "ix_agent_execs_agency_agent_created",
        "agent_executions",
        ["agency_id", "agent_name", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_agent_execs_wf_created",
        "agent_executions",
        ["workflow_id", "created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_agent_executions_agency_id"),
        "agent_executions",
        ["agency_id"],
        unique=False,
    )

    op.create_table(
        "workflow_events",
        sa.Column("agency_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("workflow_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("sequence_no", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("from_state", sa.String(length=32), nullable=True),
        sa.Column("to_state", sa.String(length=32), nullable=False),
        sa.Column("node_name", sa.String(length=64), nullable=False),
        sa.Column("summary", sa.String(length=400), nullable=False),
        sa.Column("payload_json", json_type, nullable=False),
        sa.Column("correlation_id", sa.String(length=120), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.CheckConstraint(
            "sequence_no >= 1", name=op.f("ck_workflow_events_workflow_events_seq_positive")
        ),
        sa.ForeignKeyConstraint(
            ["agency_id"],
            ["agencies.id"],
            name=op.f("fk_workflow_events_agency_id_agencies"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["workflow_id", "agency_id"],
            ["workflows.id", "workflows.agency_id"],
            name="fk_workflow_events_workflow_agency",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workflow_events")),
        sa.UniqueConstraint("workflow_id", "sequence_no", name="uq_workflow_events_seq"),
    )
    op.create_index(
        op.f("ix_workflow_events_agency_id"),
        "workflow_events",
        ["agency_id"],
        unique=False,
    )
    op.create_index(
        "ix_workflow_events_wf_seq",
        "workflow_events",
        ["workflow_id", "sequence_no"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_workflow_events_wf_seq", table_name="workflow_events")
    op.drop_index(op.f("ix_workflow_events_agency_id"), table_name="workflow_events")
    op.drop_table("workflow_events")

    op.drop_index(op.f("ix_agent_executions_agency_id"), table_name="agent_executions")
    op.drop_index("ix_agent_execs_wf_created", table_name="agent_executions")
    op.drop_index("ix_agent_execs_agency_agent_created", table_name="agent_executions")
    op.drop_table("agent_executions")

    op.drop_index("ix_workflow_tasks_wf_started", table_name="workflow_tasks")
    op.drop_index(op.f("ix_workflow_tasks_agency_id"), table_name="workflow_tasks")
    op.drop_table("workflow_tasks")

    op.drop_index("uq_workflows_agency_type_idempotency", table_name="workflows")
    op.drop_index(op.f("ix_workflows_trigger_event_id"), table_name="workflows")
    op.drop_index(op.f("ix_workflows_recommendation_id"), table_name="workflows")
    op.drop_index("ix_workflows_agency_status_created", table_name="workflows")
    op.drop_index("ix_workflows_agency_shift_created", table_name="workflows")
    op.drop_index(op.f("ix_workflows_agency_id"), table_name="workflows")
    op.drop_table("workflows")
