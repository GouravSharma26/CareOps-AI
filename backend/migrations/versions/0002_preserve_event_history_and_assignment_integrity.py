"""preserve_event_history_and_assignment_integrity

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-14 19:40:02.476964
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002"
down_revision: str | Sequence[str] | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "seed_runs",
        sa.Column("dataset_version", sa.String(length=64), nullable=False),
        sa.Column("generator_version", sa.String(length=64), nullable=False),
        sa.Column("profile", sa.String(length=64), nullable=False),
        sa.Column("seed", sa.Integer(), nullable=False),
        sa.Column("dataset_checksum", sa.String(length=64), nullable=False),
        sa.Column(
            "parameters_json",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "record_counts_json",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("status", sa.String(length=32), server_default="in_progress", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "status IN ('in_progress', 'completed', 'failed')",
            name=op.f("ck_seed_runs_seed_run_status"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_seed_runs")),
        sa.UniqueConstraint(
            "dataset_version",
            "profile",
            "seed",
            name="uq_seed_runs_dataset_profile_seed",
        ),
    )

    op.drop_constraint(op.f("fk_shift_events_shift_agency"), "shift_events", type_="foreignkey")
    op.drop_constraint(
        op.f("fk_shift_events_agency_id_agencies"), "shift_events", type_="foreignkey"
    )
    op.drop_constraint(op.f("fk_shift_events_caregiver_agency"), "shift_events", type_="foreignkey")
    op.create_foreign_key(
        op.f("fk_shift_events_agency_id_agencies"),
        "shift_events",
        "agencies",
        ["agency_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_shift_events_caregiver_agency",
        "shift_events",
        "caregivers",
        ["caregiver_id", "agency_id"],
        ["id", "agency_id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_shift_events_shift_agency",
        "shift_events",
        "shifts",
        ["shift_id", "agency_id"],
        ["id", "agency_id"],
        ondelete="RESTRICT",
    )

    op.execute("ALTER TABLE shift_assignments DROP CONSTRAINT excl_caregiver_confirmed_overlap")
    op.execute(
        "ALTER TABLE shift_assignments ADD CONSTRAINT excl_caregiver_confirmed_overlap "
        "EXCLUDE USING gist (caregiver_id WITH =, "
        "tstzrange(assignment_start_at, assignment_end_at, '[)') WITH &&) "
        "WHERE (status IN ('confirmed', 'completed'))"
    )

    op.drop_constraint(op.f("ck_shifts_shift_status"), "shifts", type_="check")
    op.create_check_constraint(
        op.f("ck_shifts_shift_status"),
        "shifts",
        "status IN ('scheduled', 'uncovered', 'in_recovery', 'assigned', 'completed', "
        "'cancelled', 'archived')",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_shifts_shift_status"), "shifts", type_="check")
    op.create_check_constraint(
        op.f("ck_shifts_shift_status"),
        "shifts",
        "status IN ('scheduled', 'uncovered', 'in_recovery', 'assigned', 'completed', 'cancelled')",
    )

    op.execute("ALTER TABLE shift_assignments DROP CONSTRAINT excl_caregiver_confirmed_overlap")
    op.execute(
        "ALTER TABLE shift_assignments ADD CONSTRAINT excl_caregiver_confirmed_overlap "
        "EXCLUDE USING gist (caregiver_id WITH =, "
        "tstzrange(assignment_start_at, assignment_end_at, '[)') WITH &&) "
        "WHERE (status = 'confirmed')"
    )

    op.drop_constraint("fk_shift_events_shift_agency", "shift_events", type_="foreignkey")
    op.drop_constraint("fk_shift_events_caregiver_agency", "shift_events", type_="foreignkey")
    op.drop_constraint(
        op.f("fk_shift_events_agency_id_agencies"), "shift_events", type_="foreignkey"
    )
    op.create_foreign_key(
        "fk_shift_events_caregiver_agency",
        "shift_events",
        "caregivers",
        ["caregiver_id", "agency_id"],
        ["id", "agency_id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        op.f("fk_shift_events_agency_id_agencies"),
        "shift_events",
        "agencies",
        ["agency_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_shift_events_shift_agency",
        "shift_events",
        "shifts",
        ["shift_id", "agency_id"],
        ["id", "agency_id"],
        ondelete="CASCADE",
    )
    op.drop_table("seed_runs")
