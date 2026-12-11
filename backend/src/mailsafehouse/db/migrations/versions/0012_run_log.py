"""Each job run keeps its own log.

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-05 12:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "job_run_log",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column(
            "run_fk",
            sa.BigInteger(),
            sa.ForeignKey("job_run.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("entry", postgresql.JSONB(), nullable=False),
    )
    op.create_index("ix_job_run_log_run", "job_run_log", ["run_fk", "id"])
    op.create_index("ix_job_run_log_at", "job_run_log", ["at"])


def downgrade() -> None:
    op.drop_table("job_run_log")
