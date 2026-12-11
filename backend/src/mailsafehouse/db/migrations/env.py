"""Alembic environment: runs migrations with a PostgreSQL advisory lock.

The lock makes it safe for several containers to start at once; only one
migrates, the others wait and then find nothing to do.
"""

from alembic import context
from sqlalchemy import create_engine, pool, text

from mailsafehouse.core.config import get_settings
from mailsafehouse.db.models import Base

MIGRATION_LOCK_ID = 365_000_001


def run() -> None:
    """Run migrations online against the configured database."""
    url = (
        context.config.get_main_option("sqlalchemy.url")
        or get_settings().database_url.get_secret_value()
    )
    engine = create_engine(url, poolclass=pool.NullPool)
    with engine.connect() as conn:
        conn.execute(text("SELECT pg_advisory_lock(:id)"), {"id": MIGRATION_LOCK_ID})
        try:
            context.configure(connection=conn, target_metadata=Base.metadata, compare_type=True)
            with context.begin_transaction():
                context.run_migrations()
        finally:
            conn.execute(text("SELECT pg_advisory_unlock(:id)"), {"id": MIGRATION_LOCK_ID})
            conn.commit()


run()
