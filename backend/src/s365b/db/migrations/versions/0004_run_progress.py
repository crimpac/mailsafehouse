"""Live progress of a job run, and stop requests.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-02 22:30:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "job_run",
        sa.Column(
            "progress",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )
    op.add_column(
        "job_run", sa.Column("stop_requested_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("job_run", sa.Column("stop_requested_by", sa.String(length=128), nullable=True))


def downgrade() -> None:
    op.drop_column("job_run", "stop_requested_by")
    op.drop_column("job_run", "stop_requested_at")
    op.drop_column("job_run", "progress")
