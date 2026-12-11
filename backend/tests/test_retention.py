from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select, text

from mailsafehouse.db.models import (
    AuditLog,
    Item,
    ItemVersionRow,
    JobRun,
    ProtectedObjectRow,
    RepositoryConfig,
    RunStatus,
)
from mailsafehouse.db.session import Database
from mailsafehouse.jobs.locks import repository_lock
from mailsafehouse.jobs.retention import preview, purge_records, run_retention
from mailsafehouse.jobs.runner import JobRunner
from mailsafehouse.modules.registry import ModuleRegistry
from mailsafehouse.modules.sdk import (
    Checkpoint,
    ItemVersion,
    ModuleContext,
    ProtectedObject,
    SyncState,
)
from mailsafehouse.storage import FilesystemBackend, Repository
from mailsafehouse.storage.crypto import KdfParams
from tests.fake_module import FakeModule
from tests.helpers import admin_client, make_services
from tests.test_api_jobs import seed_job

FAST = KdfParams.new(time_cost=1, memory_kib=8, parallelism=1)


async def test_compact_deletes_unreferenced_blobs(tmp_path: Path) -> None:
    repo = await Repository.init(FilesystemBackend(tmp_path), "pw", kdf=FAST, pack_size=1)
    keep = await repo.put_content(b"keep me" * 100)
    gone = await repo.put_content(b"drop me" * 100)
    await repo.flush()
    mixed_keep = await repo.put_content(b"k2" * 5000)
    await repo.put_content(b"g2" * 100)
    await repo.flush()
    stats = await repo.compact(set(keep.blobs) | set(mixed_keep.blobs), min_garbage=0.0)
    assert stats.blobs_deleted == 2 and stats.bytes_freed > 0
    reopened = await Repository.open(FilesystemBackend(tmp_path), "pw")
    assert b"".join([p async for p in reopened.get_content(keep)]) == b"keep me" * 100
    assert b"".join([p async for p in reopened.get_content(mixed_keep)]) == b"k2" * 5000
    assert not reopened.has_blob(gone.blobs[0])
    # Nothing left to do.
    assert (await reopened.compact(set(keep.blobs) | set(mixed_keep.blobs))).blobs_deleted == 0


class Mutable(FakeModule):
    """Serves whatever the test puts in ``ITEMS``."""

    ITEMS: dict[str, str] = {}

    async def discover(self, ctx: ModuleContext) -> AsyncIterator[ProtectedObject]:
        yield ProtectedObject("box", "box-1", "Box 1")

    async def backup(self, ctx: ModuleContext, obj: ProtectedObject, state: SyncState) -> Any:
        seen = set(state.data.get("seen", []))
        for key, value in self.ITEMS.items():
            yield ItemVersion(key, "thing", key, content=value.encode())
        for key in seen - set(self.ITEMS):
            yield ItemVersion(key, "thing", key, deleted=True)
        yield Checkpoint(SyncState({"seen": sorted(self.ITEMS)}))


async def _age(db: Database, days: int) -> None:
    """Move every recorded time back, as if the backups ran ``days`` earlier."""
    async with db.session() as s:
        await s.execute(
            text(
                "UPDATE item_version SET valid_from = valid_from - make_interval(days => :d),"
                " valid_to = valid_to - make_interval(days => :d)"
            ),
            {"d": days},
        )


async def _current(db: Database) -> dict[str, list[tuple[bool, bool]]]:
    async with db.session() as s:
        rows = (
            await s.execute(
                select(Item.item_key, ItemVersionRow.deleted, ItemVersionRow.valid_to.is_(None))
                .join(Item, Item.id == ItemVersionRow.item_fk)
                .order_by(ItemVersionRow.id)
            )
        ).all()
    out: dict[str, list[tuple[bool, bool]]] = {}
    for key, deleted, current in rows:
        out.setdefault(key, []).append((deleted, current))
    return out


@pytest.mark.postgres
async def test_point_in_time_retention(db: Database, tmp_path: Path) -> None:
    services = make_services(db)
    services.registry = ModuleRegistry.from_classes([Mutable])
    job_id = await seed_job(db, tmp_path, services, modules=["fake"])
    runner = JobRunner(services)

    Mutable.ITEMS = {"a": "a1", "b": "b1", "c": "c1"}
    await runner.run_backup_job(job_id)
    Mutable.ITEMS = {"a": "a2", "b": "b1"}  # a changed, c deleted
    await runner.run_backup_job(job_id)
    await _age(db, 100)
    Mutable.ITEMS = {"a": "a2", "b": "b2"}  # b changes today
    await runner.run_backup_job(job_id)

    async with db.session() as s:
        repo_id = (await s.execute(select(RepositoryConfig.id))).scalar_one()
        p = await preview(s, repo_id, 30)
        assert (p.versions, p.items) == (3, 1)  # a1, c1, c's deletion marker; item c
        assert (await preview(s, repo_id, 365)).versions == 0
        assert (await preview(s, repo_id, None)).versions == 0

        # A hold protects everything of the object.
        obj = (await s.execute(select(ProtectedObjectRow))).scalars().first()
        assert obj is not None
        obj.hold = True
    async with db.session() as s:
        assert (await preview(s, repo_id, 30)).versions == 0
        obj2 = await s.get(ProtectedObjectRow, obj.id)
        assert obj2 is not None
        obj2.hold = False
        repo_row = await s.get(RepositoryConfig, repo_id)
        assert repo_row is not None
        repo_row.retention = {"keep_days": 30}

    # A backup holding the repository makes retention wait.
    async with repository_lock(db, repo_id, exclusive=False):
        run_id, skipped = await run_retention(services, repo_id, requested_by="test")
    assert skipped
    async with db.session() as s:
        run = await s.get(JobRun, run_id)
        assert run is not None and run.status is RunStatus.CANCELLED

    run_id, skipped = await run_retention(services, repo_id, requested_by="test")
    assert not skipped
    async with db.session() as s:
        run = await s.get(JobRun, run_id)
        assert run is not None and run.status is RunStatus.SUCCESS, run.error
        assert run.stats["versions_removed"] == 3 and run.stats["items_removed"] == 1
        assert run.stats["blobs_deleted"] >= 2  # a1 and c1 content
    assert await _current(db) == {
        "a": [(False, True)],  # a2: still in Microsoft 365, kept however old
        "b": [(False, False), (False, True)],  # b1 was current within the window
    }
    # What is kept still reads back.
    async with db.session() as s:
        repo_row = await s.get(RepositoryConfig, repo_id)
        assert repo_row is not None
    repo = await services.open_repository(repo_row)
    async with db.session() as s:
        contents = (await s.execute(select(ItemVersionRow.content))).scalars().all()
    from mailsafehouse.storage.repository import ContentRef

    texts = sorted(
        [
            b"".join([p async for p in repo.get_content(ContentRef.from_json(c))]).decode()
            for c in contents
            if c
        ]
    )
    assert texts == ["a2", "b1", "b2"]


@pytest.mark.postgres
async def test_retention_keeps_data_an_older_database_does_not_know(
    db: Database, tmp_path: Path
) -> None:
    services = make_services(db)
    services.registry = ModuleRegistry.from_classes([Mutable])
    job_id = await seed_job(db, tmp_path, services, modules=["fake"])
    runner = JobRunner(services)
    Mutable.ITEMS = {"a": "a1"}
    await runner.run_backup_job(job_id)
    async with db.session() as s:
        repo_row = (await s.execute(select(RepositoryConfig))).scalar_one()
        repo_id = repo_row.id
        written = repo_row.generation
        assert written >= 1  # raised by the backup's catalog commits
        # As if this database were restored from a dump taken while the backup
        # ran, before its first commit: it knows none of its versions.
        repo_row.generation = 0
        await s.execute(text("DELETE FROM item_version"))
    repo = await services.open_repository(repo_row)
    assert await repo.read_generation() == written
    packs = sorted((tmp_path / "repo").rglob("packs/*/*")) or sorted(tmp_path.rglob("packs/*/*"))
    assert packs

    run_id, _ = await run_retention(services, repo_id, requested_by="test")
    async with db.session() as s:
        run = await s.get(JobRun, run_id)
        assert run is not None and run.status is RunStatus.WARNING
        assert run.error and "No space was reclaimed" in run.error
    assert sorted(tmp_path.rglob("packs/*/*")) == packs  # nothing deleted

    # Later backups do not hide the mismatch.
    await runner.run_backup_job(job_id)
    async with db.session() as s:
        assert (await s.get(RepositoryConfig, repo_id)).generation == 0  # type: ignore[union-attr]
    assert await repo.read_generation() == written


@pytest.mark.postgres
async def test_purge_old_audit_entries(db: Database) -> None:
    services = make_services(db)
    async with db.session() as s:
        s.add_all(
            [
                AuditLog(actor="x", action="old", at=datetime.now(UTC) - timedelta(days=3000)),
                AuditLog(actor="x", action="new"),
            ]
        )
    assert (await purge_records(services))["audit_log"] == 1
    async with db.session() as s:
        assert [a.action for a in (await s.execute(select(AuditLog))).scalars()] == ["new"]


@pytest.mark.postgres
async def test_retention_api(db: Database, tmp_path: Path) -> None:
    queued: list[tuple[int, str]] = []

    async def enqueue(repo_id: int, who: str) -> None:
        queued.append((repo_id, who))

    async with admin_client(db, retention_factory=enqueue) as (c, services):
        services.registry = ModuleRegistry.from_classes([FakeModule])
        job_id = await seed_job(db, tmp_path, services, modules=["fake"])
        await JobRunner(services).run_backup_job(job_id)
        repo_id = (await c.get("/api/v1/repositories")).json()[0]["id"]

        got = (await c.get(f"/api/v1/repositories/{repo_id}/retention")).json()
        assert got["keep_days"] is None and got["versions"] == 0
        r = await c.get(f"/api/v1/repositories/{repo_id}/retention/preview?keep_days=365")
        assert r.status_code == 200 and r.json()["keep_days"] == 365
        # Shorter than "forever": refused until confirmed.
        r = await c.put(f"/api/v1/repositories/{repo_id}/retention", json={"keep_days": 1095})
        assert r.status_code == 409
        r = await c.put(
            f"/api/v1/repositories/{repo_id}/retention", json={"keep_days": 1095, "confirm": True}
        )
        assert r.status_code == 200 and r.json()["keep_days"] == 1095
        assert (await c.get("/api/v1/repositories")).json()[0]["keep_days"] == 1095
        bad = await c.put(f"/api/v1/repositories/{repo_id}/retention", json={"keep_days": 0})
        assert bad.status_code == 422
        r = await c.put(f"/api/v1/repositories/{repo_id}/retention", json={"keep_days": None})
        assert r.json()["keep_days"] is None

        assert (await c.post(f"/api/v1/repositories/{repo_id}/retention/run")).status_code == 202
        assert queued == [(repo_id, "breakglass")]

        obj_id = (await c.get("/api/v1/browse/objects")).json()["objects"][0]["id"]
        r = await c.put(f"/api/v1/objects/{obj_id}/hold", json={"hold": True})
        assert r.status_code == 422  # a reason is required
        r = await c.put(f"/api/v1/objects/{obj_id}/hold", json={"hold": True, "reason": "Case 12"})
        assert r.json()["hold"] is True and r.json()["hold_by"] == "breakglass"
        held = (await c.get("/api/v1/browse/objects", params={"hold": True})).json()
        assert held["total"] == 1
        objs = held["objects"]
        assert objs[0]["hold"] and objs[0]["hold_reason"] == "Case 12"
        r = await c.put(f"/api/v1/objects/{obj_id}/hold", json={"hold": False})
        assert r.json()["hold"] is False and r.json()["hold_reason"] is None

        hk = (await c.get("/api/v1/settings/housekeeping")).json()
        assert hk == {"audit_log_days": 2192, "alert_days": 365, "run_log_days": 90, "run_hour": 3}
        r = await c.put("/api/v1/settings/housekeeping", json=hk | {"run_hour": 2})
        assert r.json()["run_hour"] == 2
        r = await c.put("/api/v1/settings/housekeeping", json=hk | {"audit_log_days": 5})
        assert r.status_code == 422


async def test_stale_reader_finds_rewritten_pack(tmp_path: Path) -> None:
    writer = await Repository.init(FilesystemBackend(tmp_path), "pw", kdf=FAST, pack_size=1 << 20)
    keep = await writer.put_content(b"keep" * 1000)
    await writer.put_content(b"drop" * 1000)
    await writer.flush()
    reader = await Repository.open(FilesystemBackend(tmp_path), "pw")  # index read now
    await writer.compact(set(keep.blobs), min_garbage=0.0)
    assert b"".join([p async for p in reader.get_content(keep)]) == b"keep" * 1000


@pytest.mark.postgres
async def test_repair_unreadable_blob(db: Database, tmp_path: Path) -> None:
    from mailsafehouse.jobs.repair import check_repository
    from mailsafehouse.storage.repository import ContentRef

    services = make_services(db)
    services.registry = ModuleRegistry.from_classes([Mutable])
    job_id = await seed_job(db, tmp_path, services, modules=["fake"])
    Mutable.ITEMS = {"a": "a1", "b": "b1"}
    runner = JobRunner(services)
    await runner.run_backup_job(job_id)
    async with db.session() as s:
        repo_row = (await s.execute(select(RepositoryConfig))).scalars().one()
        a_ref = (
            await s.execute(
                select(ItemVersionRow.content)
                .join(Item, Item.id == ItemVersionRow.item_fk)
                .where(Item.item_key == "a")
            )
        ).scalar_one()
    repo = await services.open_repository(repo_row)
    # Data this database does not know about (e.g. after restoring an older
    # dump): repair must leave it alone.
    unknown = await repo.put_content(b"unknown" * 500)
    await repo.flush()
    # Corrupt a's blob in its pack.
    bad = ContentRef.from_json(a_ref).blobs[0]
    loc = repo._index[bad]
    path = Path(repo.backend.root) / loc.pack  # type: ignore[attr-defined]
    raw = bytearray(path.read_bytes())
    raw[loc.offset + loc.length // 2] ^= 0xFF
    path.write_bytes(bytes(raw))

    report = await check_repository(services, repo_row.id, repair=False)
    assert report.unreadable == [bad] and report.versions == 1 and not report.repaired
    report = await check_repository(services, repo_row.id, repair=True)
    assert report.repaired
    assert await _current(db) == {"b": [(False, True)]}
    assert (await services.open_repository(repo_row)).has_blob(unknown.blobs[0])
    # The next backup stores a again, as a fresh blob.
    await runner.run_backup_job(job_id)
    assert (await _current(db))["a"] == [(False, True)]
    repo = await services.open_repository(repo_row)
    assert await repo.unreadable_blobs() == set()
