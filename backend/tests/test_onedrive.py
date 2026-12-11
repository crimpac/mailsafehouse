import asyncio
import json
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
import respx
import structlog
from sqlalchemy import select

from mailsafehouse.core.catalog import Catalog
from mailsafehouse.core.engine import BackupEngine
from mailsafehouse.db.models import (
    Item,
    ItemVersionRow,
    ProtectedObjectRow,
    RepositoryConfig,
    Tenant,
)
from mailsafehouse.db.session import Database
from mailsafehouse.graph import GraphClient
from mailsafehouse.graph.auth import StaticToken
from mailsafehouse.graph.client import GRAPH_V1
from mailsafehouse.modules.onedrive import OneDriveConfig, OneDriveModule
from mailsafehouse.modules.onedrive.module import below, path_of
from mailsafehouse.modules.onedrive.quickxor import quick_xor_hash
from mailsafehouse.modules.paths import SLASH
from mailsafehouse.modules.sdk import (
    ItemVersion,
    ModuleContext,
    ModuleError,
    ProtectedObject,
    RestoreRequest,
    StoredItem,
    SyncState,
)
from mailsafehouse.modules.testing import assert_module_contract
from mailsafehouse.storage import FilesystemBackend, Repository
from mailsafehouse.storage.crypto import KdfParams
from mailsafehouse.storage.repository import ContentRef

ADA = ProtectedObject("drive", "u1", "Ada", {"upn": "ada@x.test"})


class FakeDrive:
    """Ada's OneDrive, with a delta feed like Graph's.

    Every change gets a sequence number; a delta link is the number last
    seen. Like OneDrive for Business, renaming a folder reports only the
    folder, not what is inside it, and paths are not in the feed.
    """

    def __init__(self) -> None:
        self.seq = 0
        self.items: dict[str, dict[str, Any]] = {}
        self.gone: dict[str, int] = {}  # deleted item → when
        self.expired: set[str] = set()
        self.downloads: list[str] = []
        self.page_size = 3
        self.reversed = False  # children before parents, deletions first
        self.served: dict[str, bytes] = {}  # content served instead of the stored
        self.denied: set[str] = set()  # users whose drive may not be read
        self._add("root", "root", None, folder=True)
        self._add("docs", "Documents", "root", folder=True)
        self._add("sub", "2026 Q4", "docs", folder=True)
        self._add("f1", "notes.txt", "root", content=b"hello")
        self._add("f2", "plan.docx", "docs", content=b"plan v1")
        self._add("f3", "report.pdf", "sub", content=b"%PDF report")

    def _add(
        self, iid: str, name: str, parent: str | None, *, folder: bool = False, content: bytes = b""
    ) -> None:
        self.seq += 1
        self.items[iid] = {
            "name": name,
            "parent": parent,
            "folder": folder,
            "content": content,
            "seq": self.seq,
            "v": 1,
        }

    def change(self, iid: str, **fields: Any) -> None:
        self.seq += 1
        item = self.items[iid]
        item.update(fields, seq=self.seq)
        if "content" in fields:
            item["v"] += 1

    def delete(self, iid: str) -> None:
        """Delete an item; a folder's contents go too, reported or not."""
        for child in [k for k, i in self.items.items() if i["parent"] == iid]:
            self.delete(child)
            self.gone.pop(child, None)  # only the folder itself is reported
        self.seq += 1
        del self.items[iid]
        self.gone[iid] = self.seq

    def _json(self, iid: str) -> dict[str, Any]:
        item = self.items[iid]
        out: dict[str, Any] = {"id": iid, "name": item["name"]}
        if iid == "root":
            out["root"] = {}
        if item["parent"]:
            out["parentReference"] = {"id": item["parent"], "driveId": "d1"}
        if item["folder"]:
            out["folder"] = {"childCount": 0}
        else:
            out |= {
                "file": {
                    "mimeType": "text/plain",
                    "hashes": {"quickXorHash": quick_xor_hash(item["content"])},
                },
                "size": len(item["content"]),
                "cTag": f"c{iid}.{item['v']}",
                "lastModifiedDateTime": f"2026-12-0{item['v']}T10:00:00Z",
                "lastModifiedBy": {"user": {"displayName": "Ada"}},
            }
        return out

    # -- writing (restore) -------------------------------------------------

    def child(self, parent: str, name: str) -> str | None:
        return next(
            (k for k, i in self.items.items() if i["parent"] == parent and i["name"] == name),
            None,
        )

    def free_name(self, parent: str, name: str) -> str:
        """OneDrive's rename on conflict: "a.txt" → "a 1.txt"."""
        stem, dot, ext = name.rpartition(".") if "." in name else (name, "", "")
        n, candidate = 0, name
        while self.child(parent, candidate):
            n += 1
            candidate = f"{stem} {n}{dot}{ext}"
        return candidate

    def install_writes(self, router: respx.MockRouter) -> None:
        self.sessions: dict[str, dict[str, Any]] = {}
        self.modified: dict[str, str] = {}
        items = r"/v1.0/drives/d1/items/(?P<parent>[^/:]+)"

        def root(r: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"id": "root"})

        def lookup(r: httpx.Request, parent: str, name: str) -> httpx.Response:
            if (k := self.child(parent, name)) is None:
                return httpx.Response(404, json={"error": {"code": "itemNotFound", "message": ""}})
            return httpx.Response(200, json=self._json(k))

        def create(r: httpx.Request, parent: str) -> httpx.Response:
            body = json.loads(r.content)
            name = body["name"]
            if self.child(parent, name):
                if body["@microsoft.graph.conflictBehavior"] == "fail":
                    return httpx.Response(409, json={"error": {"code": "nameAlreadyExists"}})
                name = self.free_name(parent, name)
            iid = f"n{self.seq + 1}"
            self._add(iid, name, parent, folder=True)
            return httpx.Response(201, json=self._json(iid))

        def session(r: httpx.Request, parent: str, name: str) -> httpx.Response:
            body = json.loads(r.content)["item"]
            assert body["@microsoft.graph.conflictBehavior"] == "rename"
            sid = str(len(self.sessions) + 1)
            self.sessions[sid] = {"parent": parent, "name": name, "data": b"", "item": body}
            return httpx.Response(
                200, json={"uploadUrl": f"https://upload.test/s/{sid}?tempauth=x"}
            )

        def piece(r: httpx.Request) -> httpx.Response:
            assert "authorization" not in r.headers  # the URL carries its own token
            sess = self.sessions[r.url.path.split("/")[-1]]
            start_end, total = r.headers["content-range"].removeprefix("bytes ").split("/")
            start = int(start_end.split("-")[0])
            assert start == len(sess["data"])
            sess["data"] += r.content
            if len(sess["data"]) < int(total):
                return httpx.Response(202, json={"nextExpectedRanges": [f"{len(sess['data'])}-"]})
            name = self.free_name(sess["parent"], sess["name"])
            iid = f"n{self.seq + 1}"
            self._add(iid, name, sess["parent"], content=sess["data"])
            info = sess["item"].get("fileSystemInfo") or {}
            if info:
                self.modified[iid] = info["lastModifiedDateTime"]
            return httpx.Response(201, json=self._json(iid))

        def simple(r: httpx.Request, parent: str, name: str) -> httpx.Response:
            name = self.free_name(parent, name)
            iid = f"n{self.seq + 1}"
            self._add(iid, name, parent, content=r.content)
            return httpx.Response(201, json=self._json(iid))

        def patch(r: httpx.Request, parent: str) -> httpx.Response:
            self.modified[parent] = json.loads(r.content)["fileSystemInfo"]["lastModifiedDateTime"]
            return httpx.Response(200, json=self._json(parent))

        def by_path(r: httpx.Request, rest: str) -> httpx.Response:
            at = "root"
            for name in rest.split("/"):
                found = self.child(at, name)
                if found is None:
                    return httpx.Response(
                        404, json={"error": {"code": "itemNotFound", "message": ""}}
                    )
                at = found
            return httpx.Response(200, json=self._json(at))

        router.get(path__regex=r"^/v1.0/drives/d1/root$").mock(side_effect=root)
        router.get(path__regex=r"^/v1.0/drives/d1/root:/(?P<rest>.+)$").mock(side_effect=by_path)
        router.get(path__regex=items + r":/(?P<name>[^/:]+)$").mock(side_effect=lookup)
        router.post(path__regex=items + r"/children$").mock(side_effect=create)
        router.post(path__regex=items + r":/(?P<name>[^/:]+):/createUploadSession$").mock(
            side_effect=session
        )
        router.put(path__regex=items + r":/(?P<name>[^/:]+):/content$").mock(side_effect=simple)
        router.patch(path__regex=items + r"$").mock(side_effect=patch)
        router.put(url__startswith="https://upload.test/s/").mock(side_effect=piece)
        router.delete(url__startswith="https://upload.test/s/").mock(
            return_value=httpx.Response(204)
        )

    def install(self, router: respx.MockRouter) -> None:
        def users(r: httpx.Request) -> httpx.Response:
            base = {"accountEnabled": True, "userType": "Member"}
            return httpx.Response(
                200,
                json={
                    "value": [
                        base | {"id": "u1", "displayName": "Ada", "userPrincipalName": "ada@x"},
                        base | {"id": "u2", "displayName": "No OneDrive"},
                        base | {"id": "u3", "displayName": "Guest", "userType": "Guest"},
                        base | {"id": "u4", "displayName": "Left", "accountEnabled": False},
                    ]
                },
            )

        def batch(r: httpx.Request) -> httpx.Response:
            out = []
            for sub in json.loads(r.content)["requests"]:
                uid = sub["url"].split("/")[2]
                ok = uid in ("u1", "u4")
                out.append(
                    {"id": sub["id"], "status": 403, "body": {"error": {"code": "accessDenied"}}}
                    if uid in self.denied
                    else {"id": sub["id"], "status": 200, "body": {"id": "d1"}}
                    if ok
                    else {
                        "id": sub["id"],
                        "status": 404,
                        "body": {"error": {"code": "itemNotFound"}},
                    }
                )
            return httpx.Response(200, json={"responses": out})

        def drive(r: httpx.Request) -> httpx.Response:
            if r.url.path.endswith(("/u1/drive", "/u4/drive")):
                return httpx.Response(200, json={"id": "d1"})
            return httpx.Response(404, json={"error": {"code": "itemNotFound", "message": "x"}})

        def content(r: httpx.Request) -> httpx.Response:
            iid = r.url.path.split("/")[-2]
            self.downloads.append(iid)
            return httpx.Response(200, content=self.served.get(iid, self.items[iid]["content"]))

        def get_item(r: httpx.Request, iid: str) -> httpx.Response:
            if iid not in self.items:
                return httpx.Response(404, json={"error": {"code": "itemNotFound", "message": ""}})
            return httpx.Response(200, json=self._json(iid))

        router.get(f"{GRAPH_V1}/users").mock(side_effect=users)
        router.post(f"{GRAPH_V1}/$batch").mock(side_effect=batch)
        router.get(path__regex=r"/v1.0/users/\w+/drive$").mock(side_effect=drive)
        router.get(f"{GRAPH_V1}/drives/d1/root/delta").mock(side_effect=self._delta)
        router.get(path__regex=r"/v1.0/drives/d1/items/\w+/content$").mock(side_effect=content)
        router.get(path__regex=r"^/v1.0/drives/d1/items/(?P<iid>[^/:]+)$").mock(
            side_effect=get_item
        )

    def _delta(self, r: httpx.Request) -> httpx.Response:
        q = parse_qs(urlparse(str(r.url)).query)
        token = q.get("token", [None])[0]
        if token in self.expired:
            return httpx.Response(410, json={"error": {"code": "resyncRequired", "message": "x"}})
        since = int(token or 0)
        start = int(q.get("skip", ["0"])[0])
        # Parents come before their children, as Graph sends them.
        changed: list[dict[str, Any]] = [
            self._json(k) for k, i in self.items.items() if i["seq"] > since
        ]
        if token:
            gone = [
                {"id": k, "deleted": {"state": "deleted"}, "parentReference": {"id": "x"}}
                for k, s in self.gone.items()
                if s > since
            ]
            changed = gone + changed[::-1] if self.reversed else changed + gone
        elif self.reversed:
            changed.reverse()
        page = changed[start : start + self.page_size]
        body: dict[str, Any] = {"value": page}
        base = f"{GRAPH_V1}/drives/d1/root/delta"
        if start + self.page_size < len(changed):
            body["@odata.nextLink"] = f"{base}?token={since}&skip={start + self.page_size}"
        else:
            body["@odata.deltaLink"] = f"{base}?token={self.seq}"
        return httpx.Response(200, json=body)


def ctx(graph: GraphClient, **cfg: Any) -> ModuleContext:
    return ModuleContext("t", OneDriveConfig(**cfg), graph, structlog.get_logger())


def test_contract_and_paths() -> None:
    assert_module_contract(OneDriveModule)
    perms = OneDriveModule().required_permissions(OneDriveConfig(), restore=False)
    assert perms == {"User.Read.All", "Files.Read.All"}
    folders = {"a": ["A", "root"], "b": ["B/C", "a"], "c": ["D", "b"], "x": ["X", "root"]}
    assert path_of(folders, "root", "c") == f"A/B{SLASH}C/D"
    assert path_of(folders, "root", "root") == ""
    assert below(folders, "a") == ["a", "b", "c"]


@respx.mock
async def test_discover_drives() -> None:
    FakeDrive().install(respx.mock)
    async with GraphClient(StaticToken("t")) as g:
        found = [o async for o in OneDriveModule().discover(ctx(g))]
        assert [(o.external_id, o.display_name) for o in found] == [("u1", "Ada"), ("u4", "Left")]
        found = [o async for o in OneDriveModule().discover(ctx(g, include_disabled_users=False))]
        assert [o.external_id for o in found] == ["u1"]


@pytest.mark.postgres
@respx.mock
async def test_backup_changes_renames_and_deletions(db: Database, tmp_path: Path) -> None:
    drive = FakeDrive()
    drive.install(respx.mock)
    repo = await Repository.init(
        FilesystemBackend(tmp_path),
        "pw",
        kdf=KdfParams.new(time_cost=1, memory_kib=8, parallelism=1),
    )
    async with db.session() as s:
        t = Tenant(tenant_id="t")
        r = RepositoryConfig(name="r", location="r", repo_id=repo.repo_id, passphrase_enc="x")
        s.add_all([t, r])
        await s.flush()
        rows = await Catalog(s).sync_objects(t.id, "onedrive", [ADA], datetime.now(UTC))
        engine = BackupEngine(db, repo, r.id)
    obj: ProtectedObjectRow = rows[0]
    m = OneDriveModule()

    async def current() -> dict[str, tuple[str, str, bytes]]:
        """Current files: key → (path, name, content)."""
        async with db.session() as s:
            vs = (
                await s.execute(
                    select(Item.item_key, ItemVersionRow)
                    .join(ItemVersionRow, ItemVersionRow.item_fk == Item.id)
                    .where(
                        Item.protected_object_fk == obj.id,
                        ItemVersionRow.valid_to.is_(None),
                        ~ItemVersionRow.deleted,
                    )
                )
            ).all()
        out = {}
        for key, v in vs:
            assert v.content is not None
            ref = ContentRef.from_json(v.content)
            data = b"".join([p async for p in repo.get_content(ref)])
            out[key] = (v.path, v.name, data)
        return out

    async with GraphClient(StaticToken("t")) as g:
        c = ctx(g)
        first = await engine.backup_object(m, c, obj)
        assert first.error is None, first.error
        assert first.stats.new == 3
        assert await current() == {
            "f1": ("", "notes.txt", b"hello"),
            "f2": ("Documents", "plan.docx", b"plan v1"),
            "f3": ("Documents/2026 Q4", "report.pdf", b"%PDF report"),
        }

        # Nothing changed: nothing is read again.
        drive.downloads.clear()
        again = await engine.backup_object(m, c, obj)
        assert again.stats.new == again.stats.changed == again.stats.deleted == 0
        assert drive.downloads == []

        # A renamed folder moves what is inside it, at any depth; an edit
        # is a new version.
        drive.change("docs", name="Work")
        drive.change("f2", content=b"plan v2")
        third = await engine.backup_object(m, c, obj)
        assert third.error is None, third.error
        assert drive.downloads == ["f2"]
        now = await current()
        assert now["f2"] == ("Work", "plan.docx", b"plan v2")
        assert now["f3"][0] == "Work/2026 Q4"
        assert {change for change, _ in third.changes} == {"changed"}

        # A deleted folder takes its files with it, though only it is reported.
        drive.delete("sub")
        drive.delete("f1")
        fourth = await engine.backup_object(m, c, obj)
        assert fourth.error is None, fourth.error
        assert set(await current()) == {"f2"}

        # An expired delta link lists the drive again and finds deletions.
        async with db.session() as s:
            state = (await Catalog(s).load_state(obj.id)).data
        drive.expired.add(parse_qs(urlparse(state["delta"]).query)["token"][0])
        drive._add("f4", "new.txt", "root", content=b"new")
        del drive.items["f2"]  # deleted without a trace in the feed
        fifth = await engine.backup_object(m, c, obj)
        assert fifth.error is None, fifth.error
        assert set(await current()) == {"f4"}
        async with db.session() as s:
            assert "resync" not in (await Catalog(s).load_state(obj.id)).data


@respx.mock
async def test_user_without_a_drive_is_skipped() -> None:
    FakeDrive().install(respx.mock)
    async with GraphClient(StaticToken("t")) as g:
        nobody = ProtectedObject("drive", "u2", "No OneDrive")
        assert [r async for r in OneDriveModule().backup(ctx(g), nobody, SyncState())] == []


@pytest.mark.postgres
@respx.mock
async def test_download_files_as_zip(db: Database, tmp_path: Path) -> None:
    import io
    import zipfile

    from mailsafehouse.core.services import repo_passphrase_context
    from mailsafehouse.modules.registry import ModuleRegistry
    from tests.helpers import admin_client

    FakeDrive().install(respx.mock)
    registry = ModuleRegistry.from_classes([OneDriveModule])
    async with admin_client(db, registry=registry) as (c, services):
        repo = await Repository.init(
            FilesystemBackend(tmp_path),
            "pw",
            kdf=KdfParams.new(time_cost=1, memory_kib=8, parallelism=1),
        )
        async with db.session() as s:
            t = Tenant(tenant_id="t")
            r = RepositoryConfig(
                name="r", location=str(tmp_path), repo_id=repo.repo_id, passphrase_enc=""
            )
            s.add_all([t, r])
            await s.flush()
            r.passphrase_enc = services.secrets.encrypt(b"pw", repo_passphrase_context(r))
            rows = await Catalog(s).sync_objects(t.id, "onedrive", [ADA], datetime.now(UTC))
        async with GraphClient(StaticToken("t")) as g:
            res = await BackupEngine(db, repo, r.id).backup_object(
                OneDriveModule(), ctx(g), rows[0]
            )
            assert res.error is None, res.error

        resp = await c.post(
            "/api/v1/browse/export",
            json={"object_id": rows[0].id, "format": "zip", "path": "Documents"},
        )
        assert resp.status_code == 200, resp.text
        assert 'filename="Documents.zip"' in resp.headers["content-disposition"]
        with zipfile.ZipFile(io.BytesIO(resp.content)) as archive:
            assert sorted(archive.namelist()) == [
                "Documents/2026 Q4/report.pdf",
                "Documents/plan.docx",
            ]
            assert archive.read("Documents/plan.docx") == b"plan v1"

        # Sorted newest first by each file's own date.
        items = (
            await c.get(f"/api/v1/browse/objects/{rows[0].id}/items", params={"sort": "-date"})
        ).json()["items"]
        assert len(items) == 3


def stored(
    key: str, name: str, path: str, data: bytes, *, folder_id: str = "", ctag: str = ""
) -> StoredItem:
    async def read() -> AsyncIterator[bytes]:
        for start in range(0, len(data), 4):  # small pieces, to be regrouped
            yield data[start : start + 4]

    meta = {
        "folder_id": folder_id,
        "modified": "2026-11-30T08:00:00Z",
        "quick_xor_hash": quick_xor_hash(data),
    }
    if ctag:
        meta["ctag"] = ctag
    return StoredItem(
        object=ADA,
        version=ItemVersion(key, "file", name=name, path=path, metadata=meta),
        read=read,
        size=len(data),
    )


@respx.mock
async def test_restore_into_original_folders(monkeypatch: pytest.MonkeyPatch) -> None:
    from mailsafehouse.modules.onedrive import restore as onedrive_restore

    monkeypatch.setattr(onedrive_restore, "PIECE", 5)  # several pieces per file
    drive = FakeDrive()
    drive.install(respx.mock)
    drive.install_writes(respx.mock)
    drive.change("f1", content=b"hello again")  # edited since the backup
    drive.delete("sub")  # with report.pdf in it
    del drive.items["f2"]
    items = [
        stored("f1", "notes.txt", "", b"hello", folder_id="root", ctag="cf1.1"),
        stored("f2", "plan.docx", "Documents", b"plan v1", folder_id="docs", ctag="cf2.1"),
        stored("f3", "report.pdf", "Documents/2026 Q4", b"%PDF report", folder_id="sub"),
        stored("f5", "empty.txt", "Documents", b"", folder_id="docs"),
    ]
    async with GraphClient(StaticToken("t")) as g:
        c = replace(ctx(g), reader=g)
        result = await OneDriveModule().restore(
            c, RestoreRequest(items, options={"destination": "original"})
        )
        assert (result.restored, result.skipped, result.failed) == (4, 0, 0), result.errors
        assert result.folders_created == ["Documents/2026 Q4"]

        def at(name: str, parent: str) -> bytes:
            key = drive.child(parent, name)
            assert key, (name, parent)
            return bytes(drive.items[key]["content"])

        assert at("notes 1.txt", "root") == b"hello"  # beside the edited one
        assert at("notes.txt", "root") == b"hello again"
        assert at("plan.docx", "docs") == b"plan v1"
        sub = drive.child("docs", "2026 Q4")
        assert sub and at("report.pdf", sub) == b"%PDF report"
        assert at("empty.txt", "docs") == b""
        assert set(drive.modified.values()) == {"2026-11-30T08:00:00Z"}

        # Again: the restored files have new IDs but are found in their
        # place by name, size and content hash; nothing is doubled. The
        # edited notes.txt is still not the backed-up one.
        twice = await OneDriveModule().restore(
            c, RestoreRequest(items, options={"destination": "original"})
        )
        assert (twice.restored, twice.skipped, twice.failed) == (1, 3, 0), twice.errors
        assert drive.child("docs", "plan 1.docx") is None

        # Again: what is now in place, unchanged, is skipped.
        drive.change("f1", content=b"hello")  # back as it was backed up
        drive.items["f1"]["v"] = 1
        again = await OneDriveModule().restore(
            c, RestoreRequest(items[:1], options={"destination": "original"})
        )
        assert (again.restored, again.skipped) == (0, 1)


@respx.mock
async def test_restore_into_a_new_folder_of_another_drive() -> None:
    drive = FakeDrive()
    drive.install(respx.mock)
    drive.install_writes(respx.mock)
    items = [
        stored("f2", "plan.docx", "Documents", b"plan v1", folder_id="docs"),
        stored("f3", "report.pdf", "Documents/2026 Q4", b"%PDF", folder_id="sub"),
    ]
    other = ProtectedObject("drive", "u4", "Left")
    async with GraphClient(StaticToken("t")) as g:
        c = replace(ctx(g), reader=g)
        result = await OneDriveModule().restore(
            c,
            RestoreRequest(
                items, target=other, options={"destination": "folder", "folder_name": "Restored"}
            ),
        )
        assert (result.restored, result.skipped) == (2, 0), result.errors
        assert result.folders_created == [
            "Restored",
            "Restored/Documents",
            "Restored/Documents/2026 Q4",
        ]
        with pytest.raises(ModuleError, match="Name the folder"):
            await OneDriveModule().restore(
                c, RestoreRequest(items, options={"destination": "folder"})
            )


class Backups:
    """A catalog, repository and engine for backing up Ada's drive."""

    def __init__(self, db: Database, repo: Repository, engine: BackupEngine, obj: Any) -> None:
        self.db, self.repo, self.engine, self.obj = db, repo, engine, obj

    @classmethod
    async def make(cls, db: Database, tmp_path: Path) -> "Backups":
        repo = await Repository.init(
            FilesystemBackend(tmp_path),
            "pw",
            kdf=KdfParams.new(time_cost=1, memory_kib=8, parallelism=1),
        )
        async with db.session() as s:
            t = Tenant(tenant_id="t")
            r = RepositoryConfig(name="r", location="r", repo_id=repo.repo_id, passphrase_enc="x")
            s.add_all([t, r])
            await s.flush()
            rows = await Catalog(s).sync_objects(t.id, "onedrive", [ADA], datetime.now(UTC))
        return cls(db, repo, BackupEngine(db, repo, r.id), rows[0])

    async def run(self, c: ModuleContext) -> Any:
        return await self.engine.backup_object(OneDriveModule(), c, self.obj)

    async def files(self) -> dict[str, tuple[str, str]]:
        """Current files: key → (path, name)."""
        async with self.db.session() as s:
            rows = (
                await s.execute(
                    select(Item.item_key, ItemVersionRow.path, ItemVersionRow.name)
                    .join(ItemVersionRow, ItemVersionRow.item_fk == Item.id)
                    .where(
                        Item.protected_object_fk == self.obj.id,
                        ItemVersionRow.valid_to.is_(None),
                        ~ItemVersionRow.deleted,
                    )
                )
            ).all()
        return {k: (p, n) for k, p, n in rows}

    async def state(self) -> dict[str, Any]:
        async with self.db.session() as s:
            return dict((await Catalog(s).load_state(self.obj.id)).data)


@pytest.mark.postgres
@respx.mock
async def test_an_interrupted_full_listing_starts_again(db: Database, tmp_path: Path) -> None:
    drive = FakeDrive()
    drive.install(respx.mock)
    b = await Backups.make(db, tmp_path)
    async with GraphClient(StaticToken("t")) as g:
        assert (await b.run(ctx(g))).error is None
        # The delta link expires; the full listing is stopped after a page.
        drive.expired.add(parse_qs(urlparse((await b.state())["delta"]).query)["token"][0])
        drive.page_size = 2
        stop = asyncio.Event()
        stopping = ctx(g)
        pages = 0

        def after_a_page(**_: Any) -> None:
            nonlocal pages
            pages += 1
            if pages == 3:  # two pages (one with notes.txt) are saved by then
                stop.set()

        stopped = await b.run(replace(stopping, cancel=stop, progress=after_a_page))
        assert stopped.error and "Stopped" in stopped.error
        assert (await b.state()).get("resync") and (await b.state()).get("next")

        # The next run lists everything again: no live file is taken for deleted.
        resumed = await b.run(ctx(g))
        assert resumed.error is None, resumed.error
        assert set(await b.files()) == {"f1", "f2", "f3"}
        assert "resync" not in await b.state()


@pytest.mark.postgres
@respx.mock
async def test_folder_moved_out_of_a_deleted_folder_survives(db: Database, tmp_path: Path) -> None:
    drive = FakeDrive()
    drive.install(respx.mock)
    b = await Backups.make(db, tmp_path)
    async with GraphClient(StaticToken("t")) as g:
        assert (await b.run(ctx(g))).error is None
        # "2026 Q4" moves to the top, then Documents is deleted; the feed
        # gives the deletion first and the move on a later page.
        drive.change("sub", parent="root")
        drive.delete("docs")
        drive.reversed = True
        drive.page_size = 1
        res = await b.run(ctx(g))
        assert res.error is None, res.error
        assert await b.files() == {"f1": ("", "notes.txt"), "f3": ("2026 Q4", "report.pdf")}
        assert "docs" not in (await b.state())["folders"]


@pytest.mark.postgres
@respx.mock
async def test_file_before_its_new_folder_gets_its_full_path(db: Database, tmp_path: Path) -> None:
    drive = FakeDrive()
    drive.install(respx.mock)
    drive.reversed = True  # files first, on pages before their folders
    drive.page_size = 1
    b = await Backups.make(db, tmp_path)
    async with GraphClient(StaticToken("t")) as g:
        res = await b.run(ctx(g))
        assert res.error is None, res.error
        assert await b.files() == {
            "f1": ("", "notes.txt"),
            "f2": ("Documents", "plan.docx"),
            "f3": ("Documents/2026 Q4", "report.pdf"),
        }


@respx.mock
async def test_a_drive_that_cannot_be_read_is_still_listed() -> None:
    drive = FakeDrive()
    drive.denied.add("u4")
    drive.install(respx.mock)
    async with GraphClient(StaticToken("t")) as g:
        found = [o async for o in OneDriveModule().discover(ctx(g))]
        # Not left out (and so not taken for gone): its backup says why.
        assert [o.external_id for o in found] == ["u1", "u4"]


@pytest.mark.postgres
@respx.mock
async def test_content_is_checked_against_the_hash(db: Database, tmp_path: Path) -> None:
    drive = FakeDrive()
    drive.install(respx.mock)
    b = await Backups.make(db, tmp_path)
    async with GraphClient(StaticToken("t")) as g:
        # Not changed, but served with other content (same length, or
        # shorter): not kept, and the run says which file.
        for wrong in (b"HELLO", b"hel"):
            drive.served["f1"] = wrong
            bad = await b.run(ctx(g))
            assert bad.error and "notes.txt" in bad.error, bad.error
            assert "does not match" in bad.error
            assert "f1" not in await b.files()
        del drive.served["f1"]
        first = await b.run(ctx(g))
        assert first.error is None, first.error
        assert set(await b.files()) == {"f1", "f2", "f3"}

        # Edited between the listing and the download: the run fails, and
        # the next one reads it again with the new metadata.
        drive.change("f2", content=b"plan v2")
        real = drive._json

        def stale(iid: str) -> dict[str, Any]:
            out = real(iid)
            if iid == "f2" and drive.items["f2"]["content"] == b"plan v2":
                drive.items["f2"]["content"] = b"plan v3, saved meanwhile"
                drive.items["f2"]["v"] += 1
            return out

        drive._json = stale  # type: ignore[method-assign]
        res = await b.run(ctx(g))
        assert res.error and "changed while it was read" in res.error
        drive._json = real  # type: ignore[method-assign]
        again = await b.run(ctx(g))
        assert again.error is None, again.error


def test_division_slash_in_a_name_goes_back_as_it_was() -> None:
    from mailsafehouse.modules.onedrive.restore import onedrive_names
    from mailsafehouse.modules.paths import join

    path = join(join("", "Finance\N{DIVISION SLASH}2026"), "Q4")
    assert onedrive_names(path) == ("Finance\N{DIVISION SLASH}2026", "Q4")


@respx.mock
async def test_renamed_file_is_restored_under_its_old_name() -> None:
    drive = FakeDrive()
    drive.install(respx.mock)
    drive.install_writes(respx.mock)
    drive.change("f1", name="renamed.txt")  # same content, same cTag
    item = stored("f1", "notes.txt", "", b"hello", folder_id="root", ctag="cf1.1")
    async with GraphClient(StaticToken("t")) as g:
        c = replace(ctx(g), reader=g)
        res = await OneDriveModule().restore(
            c, RestoreRequest([item], options={"destination": "original"})
        )
        assert (res.restored, res.skipped) == (1, 0), res.errors
        assert drive.child("root", "notes.txt")


@pytest.mark.parametrize("renamed", ["docs", "sub"])
@respx.mock
async def test_file_under_a_renamed_folder_is_restored_to_its_old_path(renamed: str) -> None:
    drive = FakeDrive()
    drive.install(respx.mock)
    drive.install_writes(respx.mock)
    # The file itself is unchanged; its folder, or the one above, is renamed.
    drive.change(renamed, name="Renamed")
    item = stored(
        "f3", "report.pdf", "Documents/2026 Q4", b"%PDF report", folder_id="sub", ctag="cf3.1"
    )
    async with GraphClient(StaticToken("t")) as g:
        c = replace(ctx(g), reader=g)
        res = await OneDriveModule().restore(
            c, RestoreRequest([item], options={"destination": "original"})
        )
        assert (res.restored, res.skipped) == (1, 0), res.errors
        docs = drive.child("root", "Documents")
        assert docs and drive.child(drive.child(docs, "2026 Q4") or "", "report.pdf")


@respx.mock
async def test_upload_not_confirmed_complete_is_a_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    drive = FakeDrive()
    drive.install(respx.mock)
    drive.install_writes(respx.mock)
    respx.mock.put(url__startswith="https://upload.test/s/").mock(
        return_value=httpx.Response(202, json={"nextExpectedRanges": ["0-"]})
    )
    item = stored("f9", "new.txt", "", b"hello", folder_id="root")
    async with GraphClient(StaticToken("t")) as g:
        res = await OneDriveModule().restore(
            ctx(g), RestoreRequest([item], options={"destination": "original"})
        )
        assert (res.restored, res.failed) == (0, 1)
        assert "did not confirm" in res.errors[0]


@respx.mock
async def test_stop_during_a_restore(monkeypatch: pytest.MonkeyPatch) -> None:
    from mailsafehouse.modules.onedrive import restore as onedrive_restore

    monkeypatch.setattr(onedrive_restore, "PIECE", 5)
    drive = FakeDrive()
    drive.install(respx.mock)
    drive.install_writes(respx.mock)
    stop = asyncio.Event()
    deleted: list[str] = []
    calls = 0

    def any_piece(r: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:  # the first file, in one piece: confirmed
            return httpx.Response(201, json={"id": "n", "size": 5})
        stop.set()  # asked to stop during the second file's first piece
        return httpx.Response(202, json={"nextExpectedRanges": ["5-"]})

    respx.mock.put(url__startswith="https://upload.test/s/").mock(side_effect=any_piece)
    respx.mock.delete(url__startswith="https://upload.test/s/").mock(
        side_effect=lambda r: deleted.append(str(r.url)) or httpx.Response(204)
    )
    items = [
        stored("a", "a.txt", "", b"12345", folder_id="root"),
        stored("b", "b.txt", "", b"1234567890ab", folder_id="root"),
        stored("c", "c.txt", "", b"xyz", folder_id="root"),
    ]
    async with GraphClient(StaticToken("t")) as g:
        c = replace(ctx(g), cancel=stop)
        res = await OneDriveModule().restore(
            c, RestoreRequest(items, options={"destination": "original"})
        )
    # The first file is in; the second was abandoned between pieces (its
    # session deleted); the third never started. Nothing is raised.
    assert (res.restored, res.failed) == (1, 0)
    assert len(deleted) == 1
