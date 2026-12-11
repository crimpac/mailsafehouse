import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select

from mailsafehouse.core.catalog import VersionStats
from mailsafehouse.db.models import Event, JobRun, RunKind, RunStatus
from mailsafehouse.db.session import Database
from mailsafehouse.jobs import progress as progress_mod
from mailsafehouse.jobs.liveness import reap_stale_runs
from mailsafehouse.jobs.progress import ProgressTracker
from mailsafehouse.jobs.runner import JobRunner
from mailsafehouse.modules.registry import ModuleRegistry
from mailsafehouse.modules.sdk import (
    Checkpoint,
    ItemVersion,
    ModuleContext,
    ProtectedObject,
    SyncState,
)
from tests.fake_module import FakeModule
from tests.helpers import admin_client, make_services
from tests.test_api_jobs import seed_job


def _tracker() -> ProgressTracker:
    return ProgressTracker(None, 1, 1)  # type: ignore[arg-type]


def test_progress_by_objects_then_by_items(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [1000.0]
    monkeypatch.setattr(progress_mod.time, "monotonic", lambda: clock[0])
    t = _tracker()
    t.start_module("exchange", "Exchange Online", ("mailbox", "mailboxes"), 4)
    t.set_estimates({1: None, 2: 10, 3: 10, 4: 10})  # one unknown: progress by objects
    t.set_phase("backing_up")
    t.object_started(1, "Ada")
    t.object_progress(1, done=50, total=100, message="Inbox", unit="items")
    assert t.fraction() == pytest.approx(0.5 / 4)
    snap = t.snapshot()
    assert snap["active"] == [
        {"object": "Ada", "message": "Inbox", "done": 50, "total": 100, "unit": "items"}
    ]
    assert snap["eta_seconds"] is None  # too early to say

    t = _tracker()
    t.start_module("exchange", "Exchange Online", ("mailbox", "mailboxes"), 2)
    t.set_estimates({1: 800, 2: 200})
    t.set_phase("backing_up")
    t.object_started(1, "Ada")
    clock[0] += 60
    t.object_stats(1, VersionStats(new=250, bytes=10))
    snap = t.snapshot()
    assert snap["percent"] == 25.0 and snap["eta_seconds"] == 180
    assert snap["items_per_minute"] == 250 and snap["stored"]["bytes"] == 10
    # Ada finished with fewer items than estimated: the rest is not waited for.
    t.object_finished(1, failed=False)
    assert t.items_expected == 450 and t.fraction() == pytest.approx(250 / 450)


@pytest.mark.postgres
async def test_job_records_progress_and_runs_objects_in_parallel(
    db: Database, tmp_path: Path
) -> None:
    running = 0
    peak = 0

    class Parallel(FakeModule):
        parallel_objects = 3
        object_noun = ("box", "boxes")

        async def discover(self, ctx: ModuleContext) -> Any:
            for n in range(5):
                yield ProtectedObject("box", f"id-{n}", f"Box {n}")

        async def estimate(self, ctx: ModuleContext, obj: ProtectedObject, state: SyncState) -> int:
            return 3

        async def backup(self, ctx: ModuleContext, obj: ProtectedObject, state: SyncState) -> Any:
            nonlocal running, peak
            running += 1
            peak = max(peak, running)
            await asyncio.sleep(0.05)
            ctx.progress(done=1, total=3, message="half", unit="items")
            async for rec in super().backup(ctx, obj, state):
                yield rec
            running -= 1

    services = make_services(db)
    services.registry = ModuleRegistry.from_classes([Parallel])
    job_id = await seed_job(db, tmp_path, services, modules=["fake"])
    run_id = await JobRunner(services).run_backup_job(job_id)
    async with db.session() as s:
        run = await s.get(JobRun, run_id)
        assert run is not None
        p = run.progress
    assert peak == 3
    assert p["phase"] == "done" and p["noun"] == ["box", "boxes"]
    assert p["objects_total"] == 4 and p["objects_done"] == 4  # id-1 excluded by the job
    assert p["items_expected"] == 12 and p["items_done"] == 12
    assert p["stored"]["new"] == 12 and p["active"] == []


@pytest.mark.postgres
async def test_objects_endpoint_and_selection_rules(db: Database, tmp_path: Path) -> None:
    async with admin_client(db) as (c, services):
        services.registry = ModuleRegistry.from_classes([FakeModule])
        await seed_job(db, tmp_path, services, modules=["fake"])
        r = await c.get("/api/v1/modules/fake/objects")
        assert r.status_code == 200 and r.json()["objects"] == []
        r = await c.get("/api/v1/modules/fake/objects", params={"refresh": "true"})
        assert [o["display_name"] for o in r.json()["objects"]] == ["Box 0", "Box 1"]
        assert (await c.get("/api/v1/modules")).json()[0]["object_noun"] == ["object", "objects"]

        repo_id = (await c.get("/api/v1/repositories")).json()[0]["id"]
        base = {"name": "j", "repository_id": repo_id, "modules": ["fake"]}
        ok = await c.post(
            "/api/v1/jobs", json=base | {"selection": {"fake": {"include": ["id-0"]}}}
        )
        assert ok.status_code in (200, 201), ok.text
        for bad in ({"include": []}, {"include": "some"}, {"exclude": "id-0"}, {"other": 1}):
            r = await c.post("/api/v1/jobs", json=base | {"selection": {"fake": bad}})
            assert r.status_code == 422, bad


async def _run_row(db: Database, run_id: int) -> JobRun:
    async with db.session() as s:
        run = await s.get(JobRun, run_id)
        assert run is not None
        return run


@pytest.mark.postgres
async def test_stop_keeps_what_was_stored(db: Database, tmp_path: Path) -> None:
    class Slow(FakeModule):
        async def backup(self, ctx: ModuleContext, obj: ProtectedObject, state: SyncState) -> Any:
            n = int(state.data.get("next", 0))
            while True:
                ctx.check_cancelled()
                yield ItemVersion(f"item-{n}", "thing", f"Thing {n}", content=f"d{n}".encode())
                n += 1
                yield Checkpoint(SyncState({"next": n}))
                await asyncio.sleep(0.01)

    services = make_services(db)
    services.registry = ModuleRegistry.from_classes([Slow])
    job_id = await seed_job(db, tmp_path, services, modules=["fake"])
    runner = JobRunner(services)
    runner.progress_interval = 0.05
    task = asyncio.create_task(runner.run_backup_job(job_id, requested_by="ada"))
    async with admin_client(db) as (c, _):
        run_id = None
        for _ in range(100):
            await asyncio.sleep(0.05)
            runs = (await c.get("/api/v1/runs")).json()
            if runs and runs[0]["status"] == "running" and runs[0]["progress"].get("items_done"):
                run_id = runs[0]["id"]
                break
        assert run_id is not None
        active = (await c.get("/api/v1/runs?active=true")).json()
        assert [r["id"] for r in active] == [run_id] and active[0]["job_name"]
        # Run now refuses while it runs.
        assert (await c.post(f"/api/v1/jobs/{job_id}/run")).status_code == 409
        r = await c.post(f"/api/v1/runs/{run_id}/stop")
        assert r.status_code == 200 and r.json()["stop_requested"] is True
        assert await asyncio.wait_for(task, 10) == run_id
        run = await _run_row(db, run_id)
        assert run.status is RunStatus.CANCELLED and "Stopped by breakglass" in (run.error or "")
        assert run.stats["totals"]["new"] > 0  # committed items stay
        assert (await c.post(f"/api/v1/runs/{run_id}/stop")).status_code == 409
        async with db.session() as s:
            types = [e.type for e in (await s.execute(select(Event))).scalars()]
        assert "job_stopped" in types


@pytest.mark.postgres
async def test_overlap_is_skipped_and_dead_runs_are_reaped(db: Database, tmp_path: Path) -> None:
    services = make_services(db)
    services.registry = ModuleRegistry.from_classes([FakeModule])
    job_id = await seed_job(db, tmp_path, services, modules=["fake"])
    now = datetime.now(UTC)
    async with db.session() as s:
        live = JobRun(
            job_fk=job_id,
            kind=RunKind.BACKUP,
            status=RunStatus.RUNNING,
            started_at=now - timedelta(hours=1),
            progress={"updated_at": now.isoformat()},
        )
        dead = JobRun(
            job_fk=job_id,
            kind=RunKind.BACKUP,
            status=RunStatus.RUNNING,
            started_at=now - timedelta(hours=2),
        )
        s.add_all([live, dead])
        await s.flush()
        live_id, dead_id = live.id, dead.id

    skipped = await JobRunner(services).run_backup_job(job_id)
    run = await _run_row(db, skipped)
    assert run.status is RunStatus.CANCELLED and f"run {live_id}" in (run.error or "")

    assert await reap_stale_runs(db, now) == [dead_id]
    assert (await _run_row(db, dead_id)).status is RunStatus.FAILED
    assert (await _run_row(db, live_id)).status is RunStatus.RUNNING
    # Later the live one goes quiet too.
    assert await reap_stale_runs(db, now + timedelta(minutes=11)) == [live_id]


@pytest.mark.postgres
async def test_stop_of_unresponsive_run_ends_it_now(db: Database, tmp_path: Path) -> None:
    async with admin_client(db) as (c, services):
        services.registry = ModuleRegistry.from_classes([FakeModule])
        job_id = await seed_job(db, tmp_path, services, modules=["fake"])
        async with db.session() as s:
            run = JobRun(
                job_fk=job_id,
                kind=RunKind.BACKUP,
                status=RunStatus.RUNNING,
                started_at=datetime.now(UTC) - timedelta(minutes=5),
            )
            s.add(run)
            await s.flush()
            run_id = run.id
        r = await c.post(f"/api/v1/runs/{run_id}/stop")
        assert r.status_code == 200 and r.json()["status"] == "cancelled"
        assert "not responding" in r.json()["error"]
