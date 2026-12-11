import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import structlog
from sqlalchemy import select

from mailsafehouse.core import runlog
from mailsafehouse.core.logging import configure_logging, get_logger
from mailsafehouse.db.models import JobRunLog
from mailsafehouse.db.session import Database
from mailsafehouse.jobs.runner import JobRunner
from tests.helpers import admin_client, make_services
from tests.test_api_jobs import seed_job


@pytest.fixture
def logging_on() -> Iterator[None]:
    root = logging.getLogger()
    handlers, level, config = root.handlers[:], root.level, structlog.get_config()
    configure_logging("INFO")
    try:
        yield
    finally:
        structlog.contextvars.clear_contextvars()
        root.handlers[:] = handlers
        root.setLevel(level)
        structlog.configure(**config)


def test_render() -> None:
    line = runlog.render(
        {
            "timestamp": "2026-12-05T18:00:00Z",
            "level": "info",
            "event": "graph.error",
            "status": 404,
            "message": "not found",
            "ids": [1, 2],
        }
    )
    assert line == (
        '2026-12-05T18:00:00Z  INFO     graph.error  status=404 message="not found" ids=[1,2]'
    )


@pytest.mark.postgres
@pytest.mark.usefixtures("logging_on")
async def test_a_run_keeps_its_own_log(db: Database, tmp_path: Path) -> None:
    services = make_services(db)
    job_id = await seed_job(db, tmp_path, services, modules=["fake"])
    async with runlog.collecting(db):
        run_id = await JobRunner(services).run_backup_job(job_id)
        # A module-level logger that knows nothing of the run, in the same task.
        get_logger("mailsafehouse.graph.client").warning("graph.retry", status=429)
        get_logger("elsewhere").info("not.for.a.run")  # no run: not kept
        structlog.contextvars.clear_contextvars()
        get_logger("elsewhere").info("after.the.run")
    async with db.session() as s:
        events = [
            e["event"]
            for e in (
                await s.execute(
                    select(JobRunLog.entry).where(JobRunLog.run_fk == run_id).order_by(JobRunLog.id)
                )
            ).scalars()
        ]
        assert "job.finished" in events
        assert events[-2:] == ["graph.retry", "not.for.a.run"]  # still the run's task
        assert "after.the.run" not in events
        assert (
            await s.execute(select(JobRunLog).where(JobRunLog.run_fk != run_id))
        ).first() is None

    async with admin_client(db) as (c, _):
        r = await c.get(f"/api/v1/runs/{run_id}/log")
        assert r.status_code == 200
        assert r.headers["content-disposition"] == f'attachment; filename="run-{run_id}.log"'
        text = r.text
        assert text.startswith(f"# Mail Safehouse, run {run_id} (backup)")
        assert "INFO     job.finished" in text
        assert "\n# Tenant " in text and " repository local (" in text
        assert "INFO     job.started" in text and "INFO     backup.object_finished" in text
        assert "WARNING  graph.retry  logger=mailsafehouse.graph.client status=429" in text
        assert (await c.get("/api/v1/runs/999999/log")).status_code == 404


@pytest.mark.postgres
@pytest.mark.usefixtures("logging_on")
async def test_a_log_is_capped(db: Database, monkeypatch: pytest.MonkeyPatch) -> None:
    from mailsafehouse.db.models import JobRun, RunKind

    monkeypatch.setattr(runlog, "MAX_LINES", 3)
    async with db.session() as s:
        run = JobRun(kind=RunKind.CHECK)
        s.add(run)
        await s.flush()
        run_id = run.id
    async with runlog.collecting(db):
        runlog.for_run(run_id)
        for n in range(5):
            get_logger("x").info("line", n=n)
        await runlog.finish(db)
        assert len(runlog._collector.counts) == 0  # forgotten once finished
        get_logger("x").info("next.job")  # not tagged with the finished run
    async with db.session() as s:
        entries = list(
            (
                await s.execute(
                    select(JobRunLog.entry).where(JobRunLog.run_fk == run_id).order_by(JobRunLog.id)
                )
            ).scalars()
        )
    assert [e.get("n") for e in entries[:3]] == [0, 1, 2]
    assert entries[3]["event"] == "log.truncated" and entries[3]["lines_not_kept"] == 2
    assert len(entries) == 4


@pytest.mark.usefixtures("logging_on")
async def test_lines_are_kept_when_the_database_is_down() -> None:
    class Down:
        def session(self) -> Any:
            raise OSError("database unreachable")

    db: Any = Down()
    runlog._collector = runlog._Collector()
    try:
        get_logger("x").bind(run_id=7).info("important")
        with pytest.raises(OSError):
            await runlog.flush(db)
        assert [e["event"] for _, e in runlog._collector.pending] == ["important"]
        await runlog.finish(db)  # never raises
        assert len(runlog._collector.pending) == 1
    finally:
        runlog._collector = None


async def test_overlapping_writes_keep_the_order() -> None:
    import asyncio
    import contextlib

    written: list[str] = []
    first_started = asyncio.Event()

    class Slow:
        @contextlib.asynccontextmanager
        async def session(self) -> Any:
            class S:
                async def execute(self, _stmt: Any, rows: list[dict[str, Any]]) -> None:
                    if not written and not first_started.is_set():
                        first_started.set()
                        await asyncio.sleep(0.05)  # the older batch is slow
                    written.extend(r["entry"]["event"] for r in rows)

            yield S()

    db: Any = Slow()
    runlog._collector = runlog._Collector()
    try:
        runlog._collector.add(1, {"event": "older"})
        background = asyncio.create_task(runlog.flush(db))
        await first_started.wait()
        runlog._collector.add(1, {"event": "newer"})
        await runlog.flush(db)  # e.g. the run's final write
        await background
        assert written == ["older", "newer"]
    finally:
        runlog._collector = None
