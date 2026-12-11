"""Retention policy per repository; legal holds on protected objects.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-03 09:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "repository",
        sa.Column(
            "retention",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )
    op.add_column(
        "protected_object",
        sa.Column("hold", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.add_column("protected_object", sa.Column("hold_reason", sa.Text(), nullable=True))
    op.add_column("protected_object", sa.Column("hold_by", sa.String(length=128), nullable=True))
    op.add_column(
        "protected_object", sa.Column("hold_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_index(
        "ix_item_version_repo_expiry",
        "item_version",
        ["repository_fk", "valid_to"],
    )


def downgrade() -> None:
    op.drop_index("ix_item_version_repo_expiry", table_name="item_version")
    for col in ("hold_at", "hold_by", "hold_reason", "hold"):
        op.drop_column("protected_object", col)
    op.drop_column("repository", "retention")
