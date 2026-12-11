"""Notification delivery state on events; service principal ID on apps.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-02 21:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "app_registration",
        sa.Column("sp_object_id", sa.String(length=64), server_default="", nullable=False),
    )
    op.add_column(
        "event",
        sa.Column(
            "delivery_status", sa.String(length=16), server_default="pending", nullable=False
        ),
    )
    op.add_column(
        "event", sa.Column("delivery_attempts", sa.Integer(), server_default="0", nullable=False)
    )
    op.add_column("event", sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_event_delivery_status", "event", ["delivery_status"])
    # Events recorded before delivery existed are history, not a backlog to email.
    op.execute("UPDATE event SET delivery_status = 'skipped' WHERE delivered_at IS NULL")
    op.execute("UPDATE event SET delivery_status = 'sent' WHERE delivered_at IS NOT NULL")


def downgrade() -> None:
    op.drop_index("ix_event_delivery_status", table_name="event")
    op.drop_column("event", "next_attempt_at")
    op.drop_column("event", "delivery_attempts")
    op.drop_column("event", "delivery_status")
    op.drop_column("app_registration", "sp_object_id")
