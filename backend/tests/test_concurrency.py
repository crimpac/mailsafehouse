import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from mailsafehouse.core.concurrency import all_or_cancel
from mailsafehouse.db.models import JobRun, RunKind, RunStatus
from mailsafehouse.db.session import Database
from mailsafehouse.jobs.liveness import heartbeat
from mailsafehouse.jobs.runner import copies_warning


async def test_all_or_cancel_stops_siblings_before_raising() -> None:
    finished: list[str] = []

    async def slow() -> None:
        await asyncio.sleep(10)
        finished.append("slow")

    async def boom() -> None:
        await asyncio.sleep(0)
        raise ValueError("nope")

    with pytest.raises(ValueError, match="nope"):
        await all_or_cancel([slow(), boom()])
    await asyncio.sleep(0)
    assert finished == []  # cancelled and awaited, not left running

    async def value(n: int) -> int:
        await asyncio.sleep(0)
        return n

    assert await all_or_cancel(value(n) for n in range(3)) == [0, 1, 2]


def test_copies_warning() -> None:
    assert copies_warning(1, None).startswith("1 item has no restore copy")
    assert copies_warning(3, "No permission.").endswith(
        "The next backup tries again. No permission."
    )


@pytest.mark.postgres
async def test_heartbeat_keeps_a_quiet_run_live(db: Database) -> None:
    old = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    async with db.session() as s:
        run = JobRun(
            kind=RunKind.RETENTION,
            status=RunStatus.RUNNING,
            requested_by="test",
            started_at=datetime.now(UTC),
            progress={"phase": "retention", "updated_at": old},
        )
        s.add(run)
        await s.flush()
        run_id = run.id
    async with heartbeat(db, run_id, every=timedelta(milliseconds=10)):
        await asyncio.sleep(0.2)
    async with db.session() as s:
        row = await s.get(JobRun, run_id)
        assert row is not None
        assert row.progress["phase"] == "retention" and row.progress["updated_at"] > old
