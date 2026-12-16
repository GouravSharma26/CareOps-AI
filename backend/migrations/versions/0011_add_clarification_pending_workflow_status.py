"""add_clarification_pending_workflow_status

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-16 13:05:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: str | Sequence[str] | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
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
        "'infeasible', 'offer_drafted', 'offer_pending', 'clarification_pending', "
        "'response_received', 'approval_pending', 'all_offers_exhausted', "
        "'failed_retryable', 'failed_final', 'escalated', 'cancelled'"
        ")",
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            "UPDATE workflows SET status = 'response_received' "
            "WHERE status = 'clarification_pending'"
        )
    )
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
