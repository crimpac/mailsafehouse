"""Sync state remembers the repository it was saved for.

A backup into another repository starts over, so that repository holds
every current item (see ``mailsafehouse.core.catalog``). Existing state belongs to
the repository of the object's newest version.

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-05 10:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("sync_state", sa.Column("repository_fk", sa.Integer(), nullable=True))
    op.create_foreign_key(
        op.f("fk_sync_state_repository_fk_repository"),
        "sync_state",
        "repository",
        ["repository_fk"],
        ["id"],
        ondelete="SET NULL",
    )
    op.execute(
        """
        UPDATE sync_state SET repository_fk = (
            SELECT v.repository_fk
            FROM item_version v JOIN item i ON i.id = v.item_fk
            WHERE i.protected_object_fk = sync_state.protected_object_fk
            ORDER BY v.valid_from DESC, v.id DESC
            LIMIT 1
        )
        """
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("fk_sync_state_repository_fk_repository"), "sync_state", type_="foreignkey"
    )
    op.drop_column("sync_state", "repository_fk")
