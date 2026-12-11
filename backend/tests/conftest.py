"""Shared fixtures.

Tests marked ``postgres`` need a disposable database in
``MAILSAFEHOUSE_TEST_DATABASE_URL`` (or the older ``S365B_TEST_DATABASE_URL``);
the schema is dropped and recreated for each test. They are skipped when the variable is not set.
"""

import os
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text

from mailsafehouse.core.config import Settings
from mailsafehouse.db.migrate import upgrade
from mailsafehouse.db.session import Database

TEST_DB = os.environ.get("MAILSAFEHOUSE_TEST_DATABASE_URL") or os.environ.get(
    "S365B_TEST_DATABASE_URL"
)


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if TEST_DB:
        return
    skip = pytest.mark.skip(reason="MAILSAFEHOUSE_TEST_DATABASE_URL not set")
    for item in items:
        if "postgres" in item.keywords:
            item.add_marker(skip)


@pytest.fixture
async def db() -> AsyncIterator[Database]:
    assert TEST_DB
    database = Database(Settings(database_url=TEST_DB))  # type: ignore[arg-type]
    async with database.engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public"))
    await database.dispose()
    upgrade(TEST_DB)
    database = Database(Settings(database_url=TEST_DB))  # type: ignore[arg-type]
    yield database
    await database.dispose()
