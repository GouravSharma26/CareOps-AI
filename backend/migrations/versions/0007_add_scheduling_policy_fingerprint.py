"""add_scheduling_policy_fingerprint

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-15 12:30:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | Sequence[str] | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "scheduling_recommendations",
        sa.Column(
            "scheduling_policy_fingerprint",
            sa.String(length=64),
            server_default="",
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("scheduling_recommendations", "scheduling_policy_fingerprint")
