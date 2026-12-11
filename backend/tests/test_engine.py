from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import func, select

from mailsafehouse.core.catalog import Catalog
from mailsafehouse.core.engine import BackupEngine
from mailsafehouse.db.models import ItemVersionRow, ProtectedObjectRow, RepositoryConfig, Tenant
from mailsafehouse.db.session import Database
from mailsafehouse.modules.sdk import (
    Checkpoint,
    ItemVersion,
    ModuleContext,
    ProtectedObject,
    SyncState,
)
from mailsafehouse.storage import FilesystemBackend, Repository
from mailsafehouse.storage.crypto import KdfParams
from tests.fake_module import FakeConfig, FakeModule

pytestmark = pytest.mark.postgres


class ScriptedModule(FakeModule):
    """Yields whatever the test puts in ``script`` for the next run."""

    id = "scripted"
    script: list[ItemVersion | Checkpoint | Exception] = []

    async def backup(self, ctx, obj, state):  # type: ignore[no-untyped-def,override]
        for rec in self.script:
            if isinstance(rec, Exception):
                raise rec
            yield rec


async def setup(db: Database, tmp_path: Path) -> tuple[BackupEngine, ProtectedObjectRow]:
    repo = await Repository.init(
        FilesystemBackend(tmp_path),
        "pw",
        kdf=KdfParams.new(time_cost=1, memory_kib=8, parallelism=1),
    )
    async with db.session() as s:
        tenant = Tenant(tenant_id="00000000-0000-0000-0000-000000000001")
        repo_row = RepositoryConfig(
            name="local", location=str(tmp_path), repo_id=repo.repo_id, passphrase_enc="x"
        )
        s.add_all([tenant, repo_row])
        await s.flush()
        rows = await Catalog(s).sync_objects(
            tenant.id, "scripted", [ProtectedObject("box", "b1", "Box 1")], datetime.now(UTC)
        )
        row, repo_fk = rows[0], repo_row.id
    return BackupEngine(db, repo, repo_fk), row


def ctx() -> ModuleContext:
    return ModuleContext("t", FakeConfig(), graph=None, log=None)  # type: ignore[arg-type]


async def versions(db: Database) -> list[ItemVersionRow]:
    async with db.session() as s:
        return list((await s.execute(select(ItemVersionRow).order_by(ItemVersionRow.id))).scalars())


async def test_new_unchanged_changed_deleted(db: Database, tmp_path: Path) -> None:
    engine, row = await setup(db, tmp_path)
    mod = ScriptedModule()

    mod.script = [ItemVersion("a", "thing", "A", content=b"v1"), Checkpoint(SyncState({"n": 1}))]
    r1 = await engine.backup_object(mod, ctx(), row)
    assert (r1.stats.new, r1.error) == (1, None)

    r2 = await engine.backup_object(mod, ctx(), row)  # same data again
    assert (r2.stats.new, r2.stats.unchanged) == (0, 1)

    mod.script = [ItemVersion("a", "thing", "A", content=b"v2"), Checkpoint(SyncState({"n": 2}))]
    r3 = await engine.backup_object(mod, ctx(), row)
    assert r3.stats.changed == 1

    mod.script = [ItemVersion("a", "thing", "A", deleted=True), Checkpoint(SyncState({"n": 3}))]
    r4 = await engine.backup_object(mod, ctx(), row)
    assert r4.stats.deleted == 1

    vs = await versions(db)
    assert [v.deleted for v in vs] == [False, False, True]
    assert vs[0].valid_to == vs[1].valid_from  # closed when replaced
    assert vs[2].valid_to is None
    async with db.session() as s:
        assert (await Catalog(s).load_state(row.id)).data == {"n": 3}

    # Content round-trips through the repository.
    ref = vs[1].content
    assert ref is not None
    from mailsafehouse.storage.repository import ContentRef

    data = b"".join([c async for c in engine.repo.get_content(ContentRef.from_json(ref))])
    assert data == b"v2"


async def test_result_says_what_the_backup_holds(db: Database, tmp_path: Path) -> None:
    """A run with no changes still records what is held, and logs it."""
    from structlog.testing import capture_logs

    engine, row = await setup(db, tmp_path)
    mod = ScriptedModule()
    mod.script = [
        ItemVersion("a", "thing", "A", content=b"12345"),
        ItemVersion("b", "thing", "B", content=b"123"),
        Checkpoint(SyncState({"n": 1})),
    ]
    r1 = await engine.backup_object(mod, ctx(), row)
    assert (r1.mode, r1.outcome, r1.held_items, r1.held_bytes) == ("first", "complete", 2, 8)

    mod.script = [Checkpoint(SyncState({"n": 2}))]  # a delta with nothing new
    with capture_logs() as logs:
        r2 = await engine.backup_object(mod, ctx(), row)
    assert (r2.mode, r2.stats.new, r2.held_items) == ("incremental", 0, 2)
    assert r2.started_at is not None and r2.finished_at is not None
    done = next(e for e in logs if e["event"] == "backup.object_finished")
    assert (done["object_id"], done["held_items"], done["outcome"]) == ("b1", 2, "complete")
    assert any(e["event"] == "backup.object_started" for e in logs)


async def test_failure_keeps_work_up_to_checkpoint(db: Database, tmp_path: Path) -> None:
    engine, row = await setup(db, tmp_path)
    mod = ScriptedModule()
    mod.script = [
        ItemVersion("a", "thing", "A", content=b"1"),
        Checkpoint(SyncState({"page": 1})),
        ItemVersion("b", "thing", "B", content=b"2"),
        RuntimeError("Graph exploded"),
    ]
    res = await engine.backup_object(mod, ctx(), row)
    assert res.error and "Graph exploded" in res.error
    assert res.stats.new == 2  # b is stored too...
    async with db.session() as s:
        assert (await Catalog(s).load_state(row.id)).data == {
            "page": 1
        }  # ...but state not advanced


async def test_sync_objects_marks_gone(db: Database, tmp_path: Path) -> None:
    _, row = await setup(db, tmp_path)
    async with db.session() as s:
        await Catalog(s).sync_objects(row.tenant_fk, "scripted", [], datetime.now(UTC))
    async with db.session() as s:
        gone = (await s.get(ProtectedObjectRow, row.id)).gone_at  # type: ignore[union-attr]
        assert gone is not None
        await Catalog(s).sync_objects(
            row.tenant_fk, "scripted", [ProtectedObject("box", "b1", "Renamed")], datetime.now(UTC)
        )
    async with db.session() as s:
        again = await s.get(ProtectedObjectRow, row.id)
        assert again is not None and again.gone_at is None and again.display_name == "Renamed"
        count = (await s.execute(select(func.count()).select_from(ProtectedObjectRow))).scalar_one()
        assert count == 1


async def _gen(items: list[bytes]) -> AsyncIterator[bytes]:
    for i in items:
        yield i


async def test_streamed_content(db: Database, tmp_path: Path) -> None:
    engine, row = await setup(db, tmp_path)
    mod = ScriptedModule()
    mod.script = [
        ItemVersion("f", "thing", "big.bin", content=_gen([b"a" * 10, b"b" * 10])),
        Checkpoint(SyncState()),
    ]
    res = await engine.backup_object(mod, ctx(), row)
    assert res.stats.bytes == 20
