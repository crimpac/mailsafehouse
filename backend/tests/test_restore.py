"""Restore: Exchange's import of restore copies, and restore runs end to end."""

import base64
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
import structlog
from sqlalchemy import select

from mailsafehouse.core.catalog import Catalog
from mailsafehouse.core.engine import BackupEngine
from mailsafehouse.core.services import repo_passphrase_context
from mailsafehouse.db.models import (
    AppPurpose,
    AppRegistration,
    AuditLog,
    Event,
    Item,
    JobRun,
    ProtectedObjectRow,
    RepositoryConfig,
    RunKind,
    RunStatus,
    Tenant,
)
from mailsafehouse.db.session import Database
from mailsafehouse.graph import GraphClient
from mailsafehouse.graph.auth import StaticToken
from mailsafehouse.graph.client import GRAPH_V1
from mailsafehouse.jobs.restore import Restorer
from mailsafehouse.modules.exchange import ExchangeConfig, ExchangeModule
from mailsafehouse.modules.registry import ModuleRegistry
from mailsafehouse.modules.sdk import (
    ItemVersion,
    ModuleContext,
    ModuleError,
    ProtectedObject,
    RestoreRequest,
    StoredItem,
)
from mailsafehouse.storage import FilesystemBackend, Repository
from mailsafehouse.storage.crypto import KdfParams
from tests.helpers import admin_client
from tests.test_exchange import MAILBOX, FakeMailbox, err

IMPORT_HOST = "https://outlook.office365.com/api/gv1.0/"


class FakeImport:
    """Exchange's import side for one mailbox: folders, sessions, imports (respx)."""

    def __init__(self, mailbox: str = "MBX:u1@t") -> None:
        self.mailbox = mailbox
        self.folders: dict[str, dict[str, Any]] = {
            "f-inbox": {"displayName": "Inbox", "parent": None, "type": "IPF.Note"},
            "f-cal": {"displayName": "Calendar", "parent": None, "type": "IPF.Appointment"},
            "f-bday": {
                "displayName": "Birthdays",
                "parent": "f-cal",
                "type": "IPF.Appointment.Birthday",
            },
            "f-con": {"displayName": "Contacts", "parent": None, "type": "IPF.Contact"},
            "f-fam": {"displayName": "Family", "parent": "f-con", "type": "IPF.Contact"},
            "f-tasks": {"displayName": "Tasks", "parent": None, "type": "IPF.Task"},
        }
        self.imported: list[tuple[str, bytes]] = []
        self.sessions = 0
        self.expired: set[str] = set()
        self.with_auth = 0
        self.denied = False

    def path(self, fid: str) -> str:
        names = []
        while fid:
            f = self.folders[fid]
            names.append(f["displayName"])
            fid = f["parent"]
        return "/".join(reversed(names))

    def install(self, router: respx.MockRouter) -> None:
        base = f"{GRAPH_V1}/admin/exchange/mailboxes/{self.mailbox}"
        child = r"/admin/exchange/mailboxes/[^/]+/folders/([^/]+)/childFolders$"
        router.get(f"{base}/folders").mock(side_effect=lambda r: self._list(None))
        router.get(path__regex=child).mock(
            side_effect=lambda r: self._list(r.url.path.split("/")[-2])
        )
        router.post(f"{base}/folders").mock(side_effect=lambda r: self._create(r, None))
        router.post(path__regex=child).mock(
            side_effect=lambda r: self._create(r, r.url.path.split("/")[-2])
        )
        router.post(f"{base}/createImportSession").mock(side_effect=self._session)
        router.post(url__startswith=IMPORT_HOST).mock(side_effect=self._import)

    def _list(self, parent: str | None) -> httpx.Response:
        rows = [
            {"id": fid, "displayName": f["displayName"], "type": f["type"]}
            for fid, f in self.folders.items()
            if f["parent"] == parent
        ]
        return httpx.Response(200, json={"value": rows})

    def _create(self, r: httpx.Request, parent: str | None) -> httpx.Response:
        body = json.loads(r.content)
        assert body["type"] in ("IPF.Note", "IPF.Appointment", "IPF.Contact", "IPF.Task")
        fid = f"f{len(self.folders)}"
        self.folders[fid] = {
            "displayName": body["displayName"],
            "parent": parent,
            "type": body["type"],
        }
        return httpx.Response(201, json={"id": fid, "displayName": body["displayName"]})

    def _session(self, r: httpx.Request) -> httpx.Response:
        if self.denied:
            return err(403, "ErrorAccessDenied")
        self.sessions += 1
        url = f"{IMPORT_HOST}Mailboxes('{self.mailbox}')/importItem?authtoken=s{self.sessions}"
        return httpx.Response(
            200, json={"importUrl": url, "expirationDateTime": "2099-01-01T00:00:00.1234567Z"}
        )

    def _import(self, r: httpx.Request) -> httpx.Response:
        if "Authorization" in r.headers:
            self.with_auth += 1
        token = r.url.params["authtoken"]
        if token in self.expired:
            return err(401, "InvalidAuthenticationToken")
        body = json.loads(r.content)
        assert body["Mode"] == "create" and "ItemId" not in body
        self.imported.append((self.path(body["FolderId"]), base64.b64decode(body["Data"])))
        return httpx.Response(200, json={"itemId": f"new{len(self.imported)}", "changeKey": "c"})


def stored(
    key: str,
    path: str,
    folder_id: str | None = "inbox",
    *,
    copy: bool = True,
    item_type: str = "message",
    change_key: str | None = None,
    modified_at: datetime | None = None,
) -> StoredItem:
    async def stream(data: bytes) -> AsyncIterator[bytes]:
        yield data

    meta: dict[str, Any] = {"folder_id": folder_id} if folder_id else {}
    if change_key:
        meta["change_key"] = change_key
    return StoredItem(
        object=MAILBOX,
        version=ItemVersion(
            item_key=key,
            item_type=item_type,
            name=key,
            path=path,
            metadata=meta,
            modified_at=modified_at,
        ),
        read=lambda: stream(b"eml"),
        extras=frozenset({"fts"}) if copy else frozenset(),
        read_extra=lambda name: stream(f"FTS {key}".encode()),
    )


def context(graph: GraphClient, *, reader: GraphClient | None = None) -> ModuleContext:
    return ModuleContext("t", ExchangeConfig(), graph, structlog.get_logger(), reader=reader)


@respx.mock
async def test_restore_into_original_folders_skips_what_is_still_there() -> None:
    box, target = FakeMailbox(), FakeImport()
    box.install(respx.mock)
    target.install(respx.mock)
    box.messages["m4"]["folder"] = "deleted"  # moved out of Projects since the backup
    items = [
        stored("m1", "Inbox"),  # still in the Inbox: skipped
        stored("m4", "Inbox/Projects", "projects"),  # moved away: restored
        stored("gone", "Inbox"),  # deleted: restored
        stored("old", "Inbox", copy=False),  # no restore copy: fails
    ]
    target.expired.add("s1")  # the first session is refused: a new one is made
    async with GraphClient(StaticToken("t")) as g:
        result = await ExchangeModule().restore(
            context(g, reader=g), RestoreRequest(items, options={"destination": "original"})
        )
    assert (result.restored, result.skipped, result.failed) == (2, 1, 1)
    assert "no restore copy" in result.errors[0]
    assert result.folders_created == ["Inbox/Projects"]
    assert sorted(target.imported) == [("Inbox", b"FTS gone"), ("Inbox/Projects", b"FTS m4")]
    assert target.with_auth == 0  # the import URL carries its own token
    assert target.sessions == 2


@respx.mock
async def test_restore_into_a_new_folder_keeps_the_structure() -> None:
    box, target = FakeMailbox(), FakeImport()
    box.install(respx.mock)
    target.install(respx.mock)
    target.folders["f-r"] = {"displayName": "Restored", "parent": None, "type": "IPF.Appointment"}
    items = [stored("m1", "Inbox"), stored("m4", "Inbox/Projects", "projects")]
    async with GraphClient(StaticToken("t")) as g:
        result = await ExchangeModule().restore(
            context(g, reader=g),
            RestoreRequest(items, options={"destination": "folder", "folder_name": "Restored"}),
        )
        # Copies, even of messages still in place; a calendar of the same name is not used.
        assert result.restored == 2 and result.skipped == 0
        assert result.folders_created == ["Restored", "Restored/Inbox", "Restored/Inbox/Projects"]
        assert sorted(p for p, _ in target.imported) == [
            "Restored/Inbox",
            "Restored/Inbox/Projects",
        ]

        with pytest.raises(ModuleError, match="Name the folder"):
            await ExchangeModule().restore(
                context(g), RestoreRequest(items, options={"destination": "folder"})
            )
        with pytest.raises(ModuleError, match="original folders or a new folder"):
            await ExchangeModule().restore(context(g), RestoreRequest(items))
        target.denied = True
        with pytest.raises(ModuleError, match="Update permissions"):
            await ExchangeModule().restore(
                context(g), RestoreRequest(items, options={"destination": "original"})
            )


@respx.mock
async def test_restore_events_and_contacts() -> None:
    box, target = FakeMailbox(), FakeImport()
    box.install(respx.mock)
    target.install(respx.mock)
    box.contacts["c2"]["folder"] = "cf0"  # moved out of Family since the backup

    # Another calendar at the top, listed before the default one.
    target.folders = {
        "f-team": {"displayName": "Team", "parent": None, "type": "IPF.Appointment"}
    } | target.folders
    box.events["e2"]["v"] = 2  # edited since the backup
    box.tasks["t2"]["v"] = 2  # edited since the backup

    def event(key: str, calendar: str, fid: str) -> StoredItem:
        return stored(key, calendar, fid, item_type="event", change_key="ck1")

    def contact(key: str, path: str, fid: str) -> StoredItem:
        return stored(key, path, fid, item_type="contact", change_key="ck1")

    def task(key: str, path: str, fid: str) -> StoredItem:
        at = datetime(2026, 12, 1, 10, 1, tzinfo=UTC)  # version 1
        return stored(key, path, fid, item_type="task", modified_at=at)

    items = [
        event("e1", "Calendar", "cal1"),  # still there, unchanged: skipped
        event("e2", "Calendar", "cal1"),  # edited since: this version restored
        event("gone", "Calendar", "cal1"),  # deleted: restored
        event("e3", "Holidays", "cal2"),  # still there: skipped
        event("lost", "Holidays", "cal2"),  # deleted: restored, calendar under Calendar
        contact("c2", "Contacts/Family", "cf1"),  # moved away: restored
        contact("c9", "Contacts/Family/Cousins", "cf2"),  # deleted: restored
        stored("m9", "Inbox"),  # a message alongside
        task("t1", "Tasks", "l1"),  # still there, unchanged: skipped
        task("t2", "Tasks", "l1"),  # edited since: restored
        task("t9", "Groceries", "l2"),  # deleted: list made under Tasks
    ]
    async with GraphClient(StaticToken("t")) as g:
        result = await ExchangeModule().restore(
            context(g, reader=g), RestoreRequest(items, options={"destination": "original"})
        )
        assert (result.restored, result.skipped, result.failed) == (8, 3, 0), result.errors
        assert sorted(p for p, _ in target.imported) == [
            "Calendar",
            "Calendar",
            "Calendar/Holidays",
            "Contacts/Family",
            "Contacts/Family/Cousins",
            "Inbox",
            "Tasks",
            "Tasks/Groceries",
        ]
        assert sorted(result.folders_created) == [
            "Calendar/Holidays",
            "Contacts/Family/Cousins",
            "Tasks/Groceries",
        ]
        holidays = next(f for f in target.folders.values() if f["displayName"] == "Holidays")
        assert holidays["type"] == "IPF.Appointment"

        target.imported.clear()
        result = await ExchangeModule().restore(
            context(g, reader=g),
            RestoreRequest(items, options={"destination": "folder", "folder_name": "Restored"}),
        )
        assert result.restored == 11
        assert sorted(p for p, _ in target.imported) == [
            *["Calendar/Restored"] * 5,
            "Contacts/Restored/Family",
            "Contacts/Restored/Family/Cousins",
            "Restored/Inbox",
            *["Tasks/Restored"] * 3,
        ]
        kinds = {
            target.path(fid): f["type"]
            for fid, f in target.folders.items()
            if "Restored" in target.path(fid)
        }
        assert kinds["Calendar/Restored"] == "IPF.Appointment"
        assert kinds["Contacts/Restored"] == "IPF.Contact"
        assert kinds["Restored"] == "IPF.Note"
        assert kinds["Tasks/Restored"] == "IPF.Task"


async def _seed(
    db: Database, tmp_path: Path, services: Any
) -> tuple[ProtectedObjectRow, int, Repository]:
    repo = await Repository.init(
        FilesystemBackend(tmp_path),
        "pw",
        kdf=KdfParams.new(time_cost=1, memory_kib=8, parallelism=1),
    )
    async with db.session() as s:
        t = Tenant(tenant_id="t")
        s.add(t)
        await s.flush()
        for purpose, granted in (
            (AppPurpose.BACKUP, ["User.Read.All", "Mail.Read"]),
            (
                AppPurpose.RESTORE,
                ["User.Read.All", "MailboxFolder.ReadWrite.All", "MailboxItem.ImportExport.All"],
            ),
        ):
            s.add(
                AppRegistration(
                    tenant_fk=t.id,
                    purpose=purpose,
                    client_id=purpose.value,
                    object_id="o",
                    cert_thumbprint="t",
                    cert_not_after=datetime(2030, 1, 1),
                    certificate_pem="",
                    private_key_enc="",
                    granted_permissions=granted,
                )
            )
        r = RepositoryConfig(
            name="r", location=str(tmp_path), repo_id=repo.repo_id, passphrase_enc=""
        )
        s.add(r)
        await s.flush()
        r.passphrase_enc = services.secrets.encrypt(b"pw", repo_passphrase_context(r))
        rows = await Catalog(s).sync_objects(
            t.id,
            "exchange",
            [MAILBOX, ProtectedObject("mailbox", "u2", "Help desk")],
            datetime.now(UTC),
        )
        return rows[0], r.id, repo


@pytest.mark.postgres
@respx.mock
async def test_restore_run_end_to_end(db: Database, tmp_path: Path) -> None:
    box, target = FakeMailbox(), FakeImport()
    box.install(respx.mock)
    target.install(respx.mock)
    queued: list[int] = []

    async def enqueue(run_id: int) -> None:
        queued.append(run_id)

    registry = ModuleRegistry.from_classes([ExchangeModule])
    async with admin_client(db, registry=registry, restore_factory=enqueue) as (c, services):
        obj, repo_id, repo = await _seed(db, tmp_path, services)
        obj_id = obj.id
        engine = BackupEngine(db, repo, repo_id)
        async with GraphClient(StaticToken("t")) as g:
            ctx = ModuleContext("t", ExchangeConfig(), g, structlog.get_logger())
            assert (await engine.backup_object(ExchangeModule(), ctx, obj)).error is None
            before = datetime.now(UTC)
            del box.messages["m2"]  # deleted after the first backup
            assert (await engine.backup_object(ExchangeModule(), ctx, obj)).error is None

        assert (await c.get("/api/v1/modules")).json()[0]["restore"] is True
        inbox = {"object_id": obj_id, "path": "Inbox", "subfolders": False}
        # Now: m1 and m3 (m2 is gone); with deleted items, m2 too.
        p = (await c.post("/api/v1/restores/preview", json=inbox)).json()
        assert (p["items"], p["without_copy"], p["folders"]) == (2, 0, 1)
        p = (
            await c.post("/api/v1/restores/preview", json=inbox | {"include_deleted": True})
        ).json()
        assert p["items"] == 3
        whole = (
            await c.post("/api/v1/restores/preview", json={"object_id": obj_id, "q": "spec"})
        ).json()
        assert whole["items"] == 1  # m4, in Inbox/Projects
        then = (
            await c.post("/api/v1/restores/preview", json=inbox | {"at": before.isoformat()})
        ).json()
        assert then["items"] == 3

        bad = await c.post("/api/v1/restores", json=inbox | {"destination": "folder"})
        assert bad.status_code == 400 and "Name the folder" in bad.text
        none = await c.post(
            "/api/v1/restores", json=inbox | {"q": "nothing like it", "destination": "original"}
        )
        assert none.status_code == 400

        # Restore the Inbox with what was deleted, into the original folders.
        r = await c.post(
            "/api/v1/restores", json=inbox | {"include_deleted": True, "destination": "original"}
        )
        assert r.status_code == 202, r.text
        run = r.json()
        assert run["kind"] == "restore" and run["status"] == "queued" and queued == [run["id"]]
        assert run["stats"]["items"] == 3 and run["stats"]["target"] == "Ada"

        await Restorer(services).run(run["id"])
        await Restorer(services).run(run["id"])  # a second delivery does nothing
        async with db.session() as s:
            done = await s.get(JobRun, run["id"])
            assert done is not None and done.status is RunStatus.SUCCESS, done.error
            assert done.kind is RunKind.RESTORE
            assert (done.stats["restored"], done.stats["skipped"]) == (1, 2)
            restore_events = [
                e
                for e in (await s.execute(select(Event))).scalars()
                if e.type.startswith("restore")
            ]
            assert [e.type for e in restore_events] == ["restore_succeeded"]
            assert restore_events[0].body["always"] is True  # notify by default
            actions = [a.action for a in (await s.execute(select(AuditLog))).scalars()]
            assert "restore.queue" in actions and "restore.finish" in actions
        # m2 came back from the version before its deletion, into the Inbox.
        assert target.imported == [("Inbox", b"FTS m2 v1")]

        runs = (await c.get("/api/v1/runs", params={"limit": 5})).json()
        assert runs[0]["id"] == run["id"]

        # A queued restore can be stopped before a worker takes it.
        async with db.session() as s:
            m1 = (await s.execute(select(Item.id).where(Item.item_key == "m1"))).scalar_one()
        r = await c.post(
            "/api/v1/restores",
            json={"object_id": obj_id, "item_ids": [m1], "destination": "original"},
        )
        assert r.status_code == 202, r.text
        stopped = await c.post(f"/api/v1/runs/{r.json()['id']}/stop")
        assert stopped.json()["status"] == "cancelled"
        await Restorer(services).run(r.json()["id"])  # nothing happens
        assert len(target.imported) == 1
