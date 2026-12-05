"""Run and create database migrations (wraps Alembic).

Migrations ship inside the package, so the container image needs no
``alembic.ini``.
"""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config

MIGRATIONS_DIR = Path(__file__).parent / "migrations"


def alembic_config(database_url: str | None = None) -> Config:
    """Build an Alembic config pointing at the packaged migrations.

    Args:
        database_url: Override the URL from settings (tests).

    Returns:
        The Alembic config.
    """
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    if database_url:
        cfg.set_main_option("sqlalchemy.url", database_url)
    return cfg


def upgrade(database_url: str | None = None, revision: str = "head") -> None:
    """Apply migrations up to ``revision``.

    Args:
        database_url: Override the URL from settings.
        revision: Target revision.
    """
    command.upgrade(alembic_config(database_url), revision)


def autogenerate(message: str, database_url: str | None = None) -> None:
    """Create a new migration from model changes (developers only).

    Args:
        message: Migration description.
        database_url: Database at the current head to compare against.
    """
    command.revision(alembic_config(database_url), message=message, autogenerate=True)
