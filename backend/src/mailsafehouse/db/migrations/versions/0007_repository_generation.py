"""Catalog generation on each repository.

Retention reclaims space only when the catalog database is at least as new
as the repository (see ``mailsafehouse.jobs.generation``).

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-03 21:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "repository",
        sa.Column("generation", sa.BigInteger(), server_default="0", nullable=False),
    )


def downgrade() -> None:
    op.drop_column("repository", "generation")
