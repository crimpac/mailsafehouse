"""At most one current version per item, enforced by the database.

The catalog code keeps it so; the constraint keeps future code paths,
migrations and repairs from breaking it.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-03 22:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_index("ix_item_version_current", table_name="item_version")
    op.create_index(
        "ix_item_version_current",
        "item_version",
        ["item_fk"],
        unique=True,
        postgresql_where=sa.text("valid_to IS NULL"),
    )
    op.create_check_constraint(
        op.f("ck_item_version_window"), "item_version", "valid_to IS NULL OR valid_to >= valid_from"
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_item_version_window"), "item_version", type_="check")
    op.drop_index("ix_item_version_current", table_name="item_version")
    op.create_index(
        "ix_item_version_current",
        "item_version",
        ["item_fk"],
        postgresql_where=sa.text("valid_to IS NULL"),
    )
