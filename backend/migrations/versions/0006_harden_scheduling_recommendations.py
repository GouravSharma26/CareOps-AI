"""harden_scheduling_recommendations

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-15 11:45:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | Sequence[str] | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "scheduling_recommendations",
        sa.Column(
            "solver_termination_status",
            sa.String(length=32),
            server_default="OPTIMAL",
            nullable=False,
        ),
    )
    op.add_column(
        "scheduling_recommendations",
        sa.Column(
            "coverage_outcome",
            sa.String(length=16),
            server_default="uncovered",
            nullable=False,
        ),
    )
    op.add_column(
        "scheduling_recommendations",
        sa.Column(
            "credential_policy_hash",
            sa.String(length=64),
            server_default="",
            nullable=False,
        ),
    )

    op.drop_constraint("sched_rec_status", "scheduling_recommendations", type_="check")
    op.create_check_constraint(
        "sched_rec_status",
        "scheduling_recommendations",
        "status IN ('proposed', 'partial', 'uncovered', 'infeasible', 'superseded', 'reviewed')",
    )
    op.create_check_constraint(
        "sched_rec_solver_termination",
        "scheduling_recommendations",
        "solver_termination_status IN ("
        "'OPTIMAL', 'FEASIBLE', 'INFEASIBLE', 'UNKNOWN', 'MODEL_INVALID'"
        ")",
    )
    op.create_check_constraint(
        "sched_rec_coverage_outcome",
        "scheduling_recommendations",
        "coverage_outcome IN ('full', 'partial', 'uncovered')",
    )

    # Deduplicate any legacy multiple active rows prior to creating the partial unique index
    op.execute(
        sa.text(
            "UPDATE scheduling_recommendations sr "
            "SET status = 'superseded' "
            "WHERE sr.status IN ('proposed', 'partial', 'uncovered', 'infeasible') "
            "AND EXISTS ("
            "  SELECT 1 FROM scheduling_recommendations newer "
            "  WHERE newer.shift_id = sr.shift_id "
            "    AND newer.status IN ('proposed', 'partial', 'uncovered', 'infeasible') "
            "    AND (newer.created_at, newer.id) > (sr.created_at, sr.id)"
            ")"
        )
    )
    op.create_index(
        "uq_sched_rec_one_active_per_shift",
        "scheduling_recommendations",
        ["shift_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('proposed', 'partial', 'uncovered', 'infeasible')"),
        sqlite_where=sa.text("status IN ('proposed', 'partial', 'uncovered', 'infeasible')"),
    )


def downgrade() -> None:
    op.drop_index("uq_sched_rec_one_active_per_shift", table_name="scheduling_recommendations")
    op.drop_constraint("sched_rec_coverage_outcome", "scheduling_recommendations", type_="check")
    op.drop_constraint("sched_rec_solver_termination", "scheduling_recommendations", type_="check")
    op.execute(
        sa.text(
            "UPDATE scheduling_recommendations SET status = 'infeasible' WHERE status = 'uncovered'"
        )
    )
    op.drop_constraint("sched_rec_status", "scheduling_recommendations", type_="check")
    op.create_check_constraint(
        "sched_rec_status",
        "scheduling_recommendations",
        "status IN ('proposed', 'partial', 'infeasible', 'superseded', 'reviewed')",
    )
    op.drop_column("scheduling_recommendations", "credential_policy_hash")
    op.drop_column("scheduling_recommendations", "coverage_outcome")
    op.drop_column("scheduling_recommendations", "solver_termination_status")
