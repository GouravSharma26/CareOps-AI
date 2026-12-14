"""enforce_append_only_shift_events

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-14 20:00:00.000000
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003"
down_revision: str | Sequence[str] | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE OR REPLACE FUNCTION prevent_shift_event_mutation()
        RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION
                'shift_events is append-only: % operation is forbidden on immutable audit event %',
                TG_OP,
                OLD.id;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_shift_events_prevent_update
            BEFORE UPDATE ON shift_events
            FOR EACH ROW
            EXECUTE FUNCTION prevent_shift_event_mutation();
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_shift_events_prevent_delete
            BEFORE DELETE ON shift_events
            FOR EACH ROW
            EXECUTE FUNCTION prevent_shift_event_mutation();
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_shift_events_prevent_delete ON shift_events;")
    op.execute("DROP TRIGGER IF EXISTS trg_shift_events_prevent_update ON shift_events;")
    op.execute("DROP FUNCTION IF EXISTS prevent_shift_event_mutation();")
