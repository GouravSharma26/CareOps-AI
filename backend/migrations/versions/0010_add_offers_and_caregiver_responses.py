"""add_offers_and_caregiver_responses

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-15 19:25:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0010"
down_revision: str | Sequence[str] | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    json_type = sa.JSON().with_variant(JSONB(), "postgresql")

    # 1. Extend workflows.status check constraint with Milestone 5 communication/offer states.
    op.drop_constraint(
        op.f("ck_workflows_workflows_status"),
        "workflows",
        type_="check",
    )
    op.create_check_constraint(
        op.f("ck_workflows_workflows_status"),
        "workflows",
        "status IN ("
        "'received', 'inspecting', 'no_recovery_needed', 'matching', "
        "'validating', 'optimizing', 'proposal_ready', 'no_candidates', "
        "'infeasible', 'offer_drafted', 'offer_pending', 'response_received', "
        "'approval_pending', 'all_offers_exhausted', "
        "'failed_retryable', 'failed_final', 'escalated', 'cancelled'"
        ")",
    )

    # 2. Create offers table (simulator-only outbound offers, strictly agency-scoped).
    op.create_table(
        "offers",
        sa.Column("agency_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("workflow_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("shift_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("caregiver_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("recommendation_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("attempt_number", sa.Integer(), server_default="1", nullable=False),
        sa.Column("status", sa.String(length=32), server_default="drafted", nullable=False),
        sa.Column("channel", sa.String(length=32), server_default="simulator", nullable=False),
        sa.Column("message_draft", sa.Text(), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("response_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("metadata_json", json_type, server_default="{}", nullable=False),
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
        sa.CheckConstraint("attempt_number >= 1", name=op.f("ck_offers_offers_attempt_positive")),
        sa.CheckConstraint(
            "status IN ("
            "'drafted', 'sent_simulated', 'accepted', 'rejected', "
            "'conditional', 'unclear', 'expired', 'cancelled'"
            ")",
            name=op.f("ck_offers_offers_status"),
        ),
        sa.CheckConstraint("channel IN ('simulator')", name=op.f("ck_offers_offers_channel")),
        sa.CheckConstraint(
            "expires_at IS NULL OR sent_at IS NULL OR expires_at > sent_at",
            name=op.f("ck_offers_offers_expires_after_sent"),
        ),
        sa.ForeignKeyConstraint(
            ["agency_id"],
            ["agencies.id"],
            name=op.f("fk_offers_agency_id_agencies"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["workflow_id", "agency_id"],
            ["workflows.id", "workflows.agency_id"],
            name="fk_offers_workflow_agency",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["shift_id", "agency_id"],
            ["shifts.id", "shifts.agency_id"],
            name="fk_offers_shift_agency",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["caregiver_id", "agency_id"],
            ["caregivers.id", "caregivers.agency_id"],
            name="fk_offers_caregiver_agency",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["recommendation_id", "agency_id"],
            ["scheduling_recommendations.id", "scheduling_recommendations.agency_id"],
            name="fk_offers_recommendation_agency",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_offers")),
        sa.UniqueConstraint("id", "agency_id", name="uq_offers_id_agency"),
        sa.UniqueConstraint("workflow_id", "attempt_number", name="uq_offers_workflow_attempt"),
    )
    op.create_index(op.f("ix_offers_agency_id"), "offers", ["agency_id"], unique=False)
    op.create_index(op.f("ix_offers_workflow_id"), "offers", ["workflow_id"], unique=False)
    op.create_index(op.f("ix_offers_shift_id"), "offers", ["shift_id"], unique=False)
    op.create_index(op.f("ix_offers_caregiver_id"), "offers", ["caregiver_id"], unique=False)
    op.create_index(
        "ix_offers_agency_workflow_attempt",
        "offers",
        ["agency_id", "workflow_id", "attempt_number"],
        unique=False,
    )
    op.create_index(
        "ix_offers_agency_shift_caregiver",
        "offers",
        ["agency_id", "shift_id", "caregiver_id"],
        unique=False,
    )
    op.create_index(
        "uq_offers_one_pending_per_workflow",
        "offers",
        ["workflow_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('drafted', 'sent_simulated')"),
        sqlite_where=sa.text("status IN ('drafted', 'sent_simulated')"),
    )
    op.create_index(
        "uq_offers_one_accepted_per_workflow",
        "offers",
        ["workflow_id"],
        unique=True,
        postgresql_where=sa.text("status = 'accepted'"),
        sqlite_where=sa.text("status = 'accepted'"),
    )

    # 3. Create caregiver_responses table (classified simulated caregiver replies).
    op.create_table(
        "caregiver_responses",
        sa.Column("agency_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("offer_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("caregiver_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("raw_simulated_text", sa.Text(), nullable=False),
        sa.Column("intent", sa.String(length=32), nullable=False),
        sa.Column("structured_payload", json_type, server_default="{}", nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("model_provider", sa.String(length=64), nullable=False),
        sa.Column("model_name", sa.String(length=120), nullable=False),
        sa.Column("prompt_version", sa.String(length=64), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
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
            "intent IN ('ACCEPT', 'REJECT', 'CONDITIONAL', 'QUESTION', 'UNCLEAR')",
            name=op.f("ck_caregiver_responses_caregiver_responses_intent"),
        ),
        sa.CheckConstraint(
            "confidence >= 0.0 AND confidence <= 1.0",
            name=op.f("ck_caregiver_responses_caregiver_responses_confidence_range"),
        ),
        sa.ForeignKeyConstraint(
            ["agency_id"],
            ["agencies.id"],
            name=op.f("fk_caregiver_responses_agency_id_agencies"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["offer_id", "agency_id"],
            ["offers.id", "offers.agency_id"],
            name="fk_caregiver_responses_offer_agency",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["caregiver_id", "agency_id"],
            ["caregivers.id", "caregivers.agency_id"],
            name="fk_caregiver_responses_caregiver_agency",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_caregiver_responses")),
        sa.UniqueConstraint("offer_id", name="uq_caregiver_responses_offer_id"),
    )
    op.create_index(
        op.f("ix_caregiver_responses_agency_id"),
        "caregiver_responses",
        ["agency_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_caregiver_responses_offer_id"),
        "caregiver_responses",
        ["offer_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_caregiver_responses_caregiver_id"),
        "caregiver_responses",
        ["caregiver_id"],
        unique=False,
    )
    op.create_index(
        "ix_caregiver_responses_agency_received",
        "caregiver_responses",
        ["agency_id", "received_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_caregiver_responses_agency_received", table_name="caregiver_responses")
    op.drop_index(op.f("ix_caregiver_responses_caregiver_id"), table_name="caregiver_responses")
    op.drop_index(op.f("ix_caregiver_responses_offer_id"), table_name="caregiver_responses")
    op.drop_index(op.f("ix_caregiver_responses_agency_id"), table_name="caregiver_responses")
    op.drop_table("caregiver_responses")

    op.drop_index("uq_offers_one_accepted_per_workflow", table_name="offers")
    op.drop_index("uq_offers_one_pending_per_workflow", table_name="offers")
    op.drop_index("ix_offers_agency_shift_caregiver", table_name="offers")
    op.drop_index("ix_offers_agency_workflow_attempt", table_name="offers")
    op.drop_index(op.f("ix_offers_caregiver_id"), table_name="offers")
    op.drop_index(op.f("ix_offers_shift_id"), table_name="offers")
    op.drop_index(op.f("ix_offers_workflow_id"), table_name="offers")
    op.drop_index(op.f("ix_offers_agency_id"), table_name="offers")
    op.drop_table("offers")

    op.drop_constraint(
        op.f("ck_workflows_workflows_status"),
        "workflows",
        type_="check",
    )
    op.create_check_constraint(
        op.f("ck_workflows_workflows_status"),
        "workflows",
        "status IN ("
        "'received', 'inspecting', 'no_recovery_needed', 'matching', "
        "'validating', 'optimizing', 'proposal_ready', 'no_candidates', "
        "'infeasible', 'failed_retryable', 'failed_final', 'escalated', 'cancelled'"
        ")",
    )
