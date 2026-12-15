"""harden_workflow_reliability_and_tenant_fks

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-15 15:25:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0009"
down_revision: str | Sequence[str] | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    json_type = sa.JSON().with_variant(JSONB(), "postgresql")

    # 1. Add composite (id, agency_id) parent uniqueness on events & recommendations.
    op.create_unique_constraint(
        "uq_shift_events_id_agency",
        "shift_events",
        ["id", "agency_id"],
    )
    op.create_unique_constraint(
        "uq_sched_recs_id_agency",
        "scheduling_recommendations",
        ["id", "agency_id"],
    )

    # 2. Enforce composite agency FKs and DB-level trigger-event uniqueness on workflows.
    op.drop_constraint(
        op.f("fk_workflows_trigger_event_id_shift_events"),
        "workflows",
        type_="foreignkey",
    )
    op.drop_constraint(
        op.f("fk_workflows_recommendation_id_scheduling_recommendations"),
        "workflows",
        type_="foreignkey",
    )
    op.create_foreign_key(
        "fk_workflows_trigger_event_agency",
        "workflows",
        "shift_events",
        ["trigger_event_id", "agency_id"],
        ["id", "agency_id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_workflows_recommendation_agency",
        "workflows",
        "scheduling_recommendations",
        ["recommendation_id", "agency_id"],
        ["id", "agency_id"],
        ondelete="RESTRICT",
    )
    op.create_index(
        "uq_workflows_trigger_event",
        "workflows",
        ["agency_id", "workflow_type", "trigger_event_id"],
        unique=True,
        postgresql_where=sa.text("trigger_event_id IS NOT NULL"),
        sqlite_where=sa.text("trigger_event_id IS NOT NULL"),
    )

    # 3. Link workflow-generated recommendations 1:1 to source_workflow_id to close commit gaps.
    op.add_column(
        "scheduling_recommendations",
        sa.Column("source_workflow_id", sa.Uuid(as_uuid=True), nullable=True),
    )
    op.create_index(
        op.f("ix_scheduling_recommendations_source_workflow_id"),
        "scheduling_recommendations",
        ["source_workflow_id"],
        unique=False,
    )
    op.create_foreign_key(
        "fk_sched_recs_source_workflow_agency",
        "scheduling_recommendations",
        "workflows",
        ["source_workflow_id", "agency_id"],
        ["id", "agency_id"],
        ondelete="RESTRICT",
    )
    op.create_index(
        "uq_sched_rec_one_per_workflow",
        "scheduling_recommendations",
        ["source_workflow_id"],
        unique=True,
        postgresql_where=sa.text("source_workflow_id IS NOT NULL"),
        sqlite_where=sa.text("source_workflow_id IS NOT NULL"),
    )

    # 4. Harden workflow_tasks with per-node idempotency, persisted outputs, and failure fields.
    op.add_column(
        "workflow_tasks",
        sa.Column(
            "idempotency_key",
            sa.String(length=200),
            nullable=False,
            server_default="",
        ),
    )
    op.alter_column("workflow_tasks", "idempotency_key", server_default=None)
    op.add_column("workflow_tasks", sa.Column("result_json", json_type, nullable=True))
    op.add_column("workflow_tasks", sa.Column("error_code", sa.String(length=64), nullable=True))
    op.add_column(
        "workflow_tasks",
        sa.Column("error_summary", sa.String(length=500), nullable=True),
    )
    op.create_unique_constraint(
        "uq_workflow_tasks_wf_node_attempt",
        "workflow_tasks",
        ["workflow_id", "node_name", "attempt_count"],
    )
    op.create_index(
        "uq_workflow_tasks_one_completed_per_node",
        "workflow_tasks",
        ["workflow_id", "node_name"],
        unique=True,
        postgresql_where=sa.text("status = 'completed'"),
        sqlite_where=sa.text("status = 'completed'"),
    )

    # 5. Create durable workflow_outbox table for cancellation-to-workflow reliability.
    op.create_table(
        "workflow_outbox",
        sa.Column("agency_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("shift_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("trigger_event_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("workflow_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column(
            "workflow_type",
            sa.String(length=48),
            server_default="shift_recovery",
            nullable=False,
        ),
        sa.Column("idempotency_key", sa.String(length=160), nullable=False),
        sa.Column(
            "status",
            sa.String(length=32),
            server_default="pending",
            nullable=False,
        ),
        sa.Column("attempt_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("payload_json", json_type, nullable=False),
        sa.Column("last_error_code", sa.String(length=64), nullable=True),
        sa.Column("last_error_message", sa.String(length=500), nullable=True),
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
        sa.CheckConstraint(
            "workflow_type IN ('shift_recovery')",
            name=op.f("ck_workflow_outbox_workflow_outbox_type"),
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'processing', 'completed', "
            "'no_recovery_needed', 'failed_retryable', 'cancelled')",
            name=op.f("ck_workflow_outbox_workflow_outbox_status"),
        ),
        sa.CheckConstraint(
            "attempt_count >= 0",
            name=op.f("ck_workflow_outbox_workflow_outbox_attempt_nonneg"),
        ),
        sa.ForeignKeyConstraint(
            ["agency_id"],
            ["agencies.id"],
            name=op.f("fk_workflow_outbox_agency_id_agencies"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["shift_id", "agency_id"],
            ["shifts.id", "shifts.agency_id"],
            name="fk_workflow_outbox_shift_agency",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["trigger_event_id", "agency_id"],
            ["shift_events.id", "shift_events.agency_id"],
            name="fk_workflow_outbox_event_agency",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["workflow_id", "agency_id"],
            ["workflows.id", "workflows.agency_id"],
            name="fk_workflow_outbox_workflow_agency",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workflow_outbox")),
        sa.UniqueConstraint("trigger_event_id", name="uq_workflow_outbox_trigger_event"),
        sa.UniqueConstraint(
            "agency_id",
            "workflow_type",
            "idempotency_key",
            name="uq_workflow_outbox_agency_key",
        ),
    )
    op.create_index(
        op.f("ix_workflow_outbox_agency_id"),
        "workflow_outbox",
        ["agency_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_workflow_outbox_workflow_id"),
        "workflow_outbox",
        ["workflow_id"],
        unique=False,
    )
    op.create_index(
        "ix_workflow_outbox_agency_status",
        "workflow_outbox",
        ["agency_id", "status", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_workflow_outbox_agency_status", table_name="workflow_outbox")
    op.drop_index(op.f("ix_workflow_outbox_workflow_id"), table_name="workflow_outbox")
    op.drop_index(op.f("ix_workflow_outbox_agency_id"), table_name="workflow_outbox")
    op.drop_table("workflow_outbox")

    op.drop_index("uq_workflow_tasks_one_completed_per_node", table_name="workflow_tasks")
    op.drop_constraint("uq_workflow_tasks_wf_node_attempt", "workflow_tasks", type_="unique")
    op.drop_column("workflow_tasks", "error_summary")
    op.drop_column("workflow_tasks", "error_code")
    op.drop_column("workflow_tasks", "result_json")
    op.drop_column("workflow_tasks", "idempotency_key")

    op.drop_index("uq_sched_rec_one_per_workflow", table_name="scheduling_recommendations")
    op.drop_constraint(
        "fk_sched_recs_source_workflow_agency",
        "scheduling_recommendations",
        type_="foreignkey",
    )
    op.drop_index(
        op.f("ix_scheduling_recommendations_source_workflow_id"),
        table_name="scheduling_recommendations",
    )
    op.drop_column("scheduling_recommendations", "source_workflow_id")

    op.drop_index("uq_workflows_trigger_event", table_name="workflows")
    op.drop_constraint("fk_workflows_recommendation_agency", "workflows", type_="foreignkey")
    op.drop_constraint("fk_workflows_trigger_event_agency", "workflows", type_="foreignkey")
    op.create_foreign_key(
        op.f("fk_workflows_recommendation_id_scheduling_recommendations"),
        "workflows",
        "scheduling_recommendations",
        ["recommendation_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        op.f("fk_workflows_trigger_event_id_shift_events"),
        "workflows",
        "shift_events",
        ["trigger_event_id"],
        ["id"],
        ondelete="RESTRICT",
    )

    op.drop_constraint("uq_sched_recs_id_agency", "scheduling_recommendations", type_="unique")
    op.drop_constraint("uq_shift_events_id_agency", "shift_events", type_="unique")
