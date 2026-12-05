"""Columns that record who did something hold any username.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-05 11:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

COLUMNS = (
    ("protected_object", "hold_by"),
    ("job_run", "requested_by"),
    ("job_run", "stop_requested_by"),
    ("audit_log", "actor"),
)


def upgrade() -> None:
    for table, column in COLUMNS:
        op.alter_column(table, column, type_=sa.String(256), existing_type=sa.String(128))


def downgrade() -> None:
    for table, column in COLUMNS:
        op.alter_column(table, column, type_=sa.String(128), existing_type=sa.String(256))
