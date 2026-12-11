"""All-day events and To Do due dates as days, not midnight UTC.

The browse view showed ``2017-09-04T00:00:00Z`` (Labor Day) as the evening
before west of Greenwich. Such values are days: keep only the date, as new
backups now store them.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-04 08:30:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE item_version
        SET metadata = metadata
            || jsonb_build_object('start', left(metadata->>'start', 10))
            || CASE WHEN metadata->>'end' IS NULL THEN '{}'::jsonb
                    ELSE jsonb_build_object('end', left(metadata->>'end', 10)) END
        WHERE metadata->>'all_day' = 'true' AND metadata->>'start' LIKE '%T%'
        """
    )
    op.execute(
        """
        UPDATE item_version AS v
        SET metadata = v.metadata || jsonb_build_object('due', left(v.metadata->>'due', 10))
        FROM item AS i
        WHERE i.id = v.item_fk AND i.item_type = 'task' AND v.metadata->>'due' LIKE '%T%'
        """
    )


def downgrade() -> None:
    """Nothing to undo: the dates read correctly either way."""
