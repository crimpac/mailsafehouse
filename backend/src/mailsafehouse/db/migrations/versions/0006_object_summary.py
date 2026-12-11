"""Item count and last backup time stored on each protected object.

Browse finds mailboxes among thousands; counting their items on every page
load would read the whole catalog.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-03 20:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "protected_object",
        sa.Column("item_count", sa.BigInteger(), server_default="0", nullable=False),
    )
    op.add_column(
        "protected_object",
        sa.Column("last_backup_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.execute(
        """
        UPDATE protected_object po
           SET item_count = c.n, last_backup_at = c.last
          FROM (SELECT i.protected_object_fk AS po, count(*) AS n, max(v.valid_from) AS last
                  FROM item i JOIN item_version v ON v.item_fk = i.id
                 WHERE v.valid_to IS NULL AND NOT v.deleted
                 GROUP BY i.protected_object_fk) c
         WHERE c.po = po.id
        """
    )


def downgrade() -> None:
    op.drop_column("protected_object", "last_backup_at")
    op.drop_column("protected_object", "item_count")
