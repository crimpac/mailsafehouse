import json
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
from mailsafehouse.modules.exchange import ExchangeConfig, ExchangeModule
from mailsafehouse.modules.exchange.restore import split_path
from mailsafehouse.modules.sdk import (
    Checkpoint,
    GroupChange,
    ItemVersion,
    ModuleContext,
    ModuleError,
    ProtectedObject,
    SyncState,
)
from mailsafehouse.modules.testing import assert_module_contract
from mailsafehouse.storage import FilesystemBackend, Repository
from mailsafehouse.storage.crypto import KdfParams

PAGE_SIZE = 2


def err(status: int, code: str) -> httpx.Response:
    return httpx.Response(status, json={"error": {"code": code, "message": code}})


class FakeMailbox:
    """One mailbox (u1) with folders, messages and delta queries, via respx."""

    def __init__(self) -> None:
        self.folders: dict[str, dict[str, Any]] = {
            "inbox": {"displayName": "Inbox", "parent": None},
            "projects": {"displayName": "Projects", "parent": "inbox"},
            "deleted": {"displayName": "Deleted Items", "parent": None},
            "junk": {"displayName": "Junk Email", "parent": None},
        }
        self.messages: dict[str, dict[str, Any]] = {
            "m1": {"folder": "inbox", "subject": "Hello", "v": 1},
            "m2": {"folder": "inbox", "subject": "Plan", "v": 1},
            "m3": {"folder": "inbox", "subject": "Lunch", "v": 1},
            "m4": {"folder": "projects", "subject": "Spec", "v": 1},
            "m5": {"folder": "deleted", "subject": "Old", "v": 1},
            "m6": {"folder": "junk", "subject": "Win a prize", "v": 1},
        }
        self.snapshots: list[dict[str, tuple[str, int]]] = []
        self.status = 200
        self.expired: set[int] = set()
        self.immutable_headers = 0
        self.export_status = 200
        self.exported: list[list[str]] = []
        # Calendars and contacts. "shared" is Bob's calendar, shared with Ada.
        self.calendars: dict[str, dict[str, str]] = {
            "cal1": {"name": "Calendar", "owner": "ada@x.test"},
            "cal2": {"name": "Holidays", "owner": "ADA@x.test"},
            "shared": {"name": "Bob's calendar", "owner": "bob@x.test"},
        }
        self.events: dict[str, dict[str, Any]] = {
            "e1": {"folder": "cal1", "subject": "Standup", "v": 1},
            "e2": {"folder": "cal1", "subject": "Review", "v": 1},
            "e3": {"folder": "cal2", "subject": "New Year", "v": 1, "allDay": True},
            "e9": {"folder": "shared", "subject": "Bob's dentist", "v": 1},
        }
        self.contact_folders: dict[str, dict[str, Any]] = {
            "cf0": {"displayName": "Contacts", "parent": None},
            "cf1": {"displayName": "Family", "parent": "cf0"},
            "cf2": {"displayName": "Cousins", "parent": "cf1"},
        }
        self.contacts: dict[str, dict[str, Any]] = {
            "c1": {"folder": "cf0", "name": "Bob Jones", "v": 1},
            "c2": {"folder": "cf1", "name": "Mum", "v": 1},
            "c3": {"folder": "cf2", "name": "Sam", "v": 1},
        }
        self.pim_status = 200
        self.full_gets: list[str] = []
        self.todo_lists: dict[str, dict[str, Any]] = {
            "l1": {"displayName": "Tasks", "wellknownListName": "defaultList"},
            "l2": {"displayName": "Groceries"},
            "lf": {"displayName": "Flagged email", "wellknownListName": "flaggedEmails"},
            "ls": {"displayName": "Bob's list", "isOwner": False},
        }
        self.tasks: dict[str, dict[str, Any]] = {
            "t1": {"list": "l1", "title": "File taxes", "status": "notStarted", "v": 1},
            "t2": {"list": "l1", "title": "Call Mum", "status": "completed", "v": 1},
            "t3": {"list": "l2", "title": "Milk", "status": "notStarted", "v": 1},
            "tf": {"list": "lf", "title": "Re: invoice", "status": "notStarted", "v": 1},
            "ts": {"list": "ls", "title": "Bob's task", "status": "notStarted", "v": 1},
        }
        self.todo_status = 200
        self.expand_refused = False
        self.root_unreadable = False

    # -- graph ---------------------------------------------------------------

    def install(self, router: respx.MockRouter) -> None:
        def users(r: httpx.Request) -> httpx.Response:
            base = {"accountEnabled": True, "userType": "Member"}
            return httpx.Response(
                200,
                json={
                    "value": [
                        base | {"id": "u1", "displayName": "Ada", "mail": "ada@x.test"},
                        base | {"id": "u2", "displayName": "Help desk", "mail": "help@x.test"},
                        base
                        | {
                            "id": "u3",
                            "displayName": "Guest",
                            "mail": "g@y.test",
                            "userType": "Guest",
                        },
                        base | {"id": "u4", "displayName": "No licence", "mail": "nl@x.test"},
                        base | {"id": "u5", "displayName": "Room 1", "mail": "room1@x.test"},
                        base | {"id": "u6", "displayName": "No mail"},
                    ]
                },
            )

        purposes = {"u1": "user", "u2": "shared", "u5": "room"}

        def batch(r: httpx.Request) -> httpx.Response:
            import json

            out = []
            for sub in json.loads(r.content)["requests"]:
                uid = sub["url"].split("/")[2]
                if self.status != 200:
                    out.append(
                        {
                            "id": sub["id"],
                            "status": self.status,
                            "body": {"error": {"code": "ErrorAccessDenied"}},
                        }
                    )
                elif uid in purposes:
                    out.append(
                        {"id": sub["id"], "status": 200, "body": {"userPurpose": purposes[uid]}}
                    )
                else:
                    out.append(
                        {
                            "id": sub["id"],
                            "status": 404,
                            "body": {"error": {"code": "MailboxNotEnabledForRESTAPI"}},
                        }
                    )
            return httpx.Response(200, json={"responses": out})

        router.get(f"{GRAPH_V1}/users").mock(side_effect=users)
        self._install_pim(router)
        router.post(f"{GRAPH_V1}/$batch").mock(side_effect=batch)
        router.get(path__regex=r"/v1.0/users/u1/mailFolders/(junkemail|deleteditems)$").mock(
            side_effect=self._well_known
        )
        router.get(f"{GRAPH_V1}/users/u1/mailFolders").mock(
            side_effect=lambda r: self._list(r, None)
        )
        router.get(path__regex=r"/v1.0/users/u1/mailFolders/(\w+)/childFolders").mock(
            side_effect=lambda r: self._list(r, r.url.path.split("/")[-2])
        )
        router.get(path__regex=r"/v1.0/users/u1/mailFolders/(\w+)/messages/delta").mock(
            side_effect=self._delta
        )
        router.get(path__regex=r"/v1.0/users/u1/mailFolders/(\w+)/messages$").mock(
            side_effect=lambda r: httpx.Response(
                200,
                json={
                    "value": [
                        {"id": k}
                        for k, m in self.messages.items()
                        if m["folder"] == r.url.path.split("/")[-2]
                    ]
                },
            )
        )
        router.get(path__regex=r"/v1.0/users/u1/messages/(\w+)/\$value").mock(
            side_effect=self._mime
        )
        router.get(path__regex=r"/v1.0/users/u1/messages/(\w+)$").mock(side_effect=self._get)
        router.get(f"{GRAPH_V1}/users/u1/settings/exchange").mock(
            return_value=httpx.Response(200, json={"primaryMailboxId": "MBX:u1@t"})
        )
        router.post(f"{GRAPH_V1}/admin/exchange/mailboxes/MBX:u1@t/exportItems").mock(
            side_effect=self._export
        )

    def _export(self, r: httpx.Request) -> httpx.Response:
        import base64
        import json

        if self.export_status != 200:
            return err(self.export_status, "ErrorAccessDenied")
        self._immutable(r)
        ids = json.loads(r.content)["itemIds"]
        self.exported.append(ids)
        out: list[dict[str, Any]] = []
        for i in ids:
            m = self.messages.get(i)
            if m is None:
                out.append({"itemId": i, "error": {"code": "ErrorItemNotFound"}})
            else:
                data = base64.b64encode(f"FTS {i} v{m['v']}".encode()).decode()
                out.append({"itemId": i, "changeKey": "ck", "data": data})
        return httpx.Response(200, json={"value": out})

    def _immutable(self, r: httpx.Request) -> None:
        if 'IdType="ImmutableId"' in r.headers.get("Prefer", ""):
            self.immutable_headers += 1

    def _well_known(self, r: httpx.Request) -> httpx.Response:
        if self.status != 200:
            return err(self.status, "ErrorAccessDenied")
        return httpx.Response(
            200,
            json={
                "id": {"junkemail": "junk", "deleteditems": "deleted"}[r.url.path.split("/")[-1]]
            },
        )

    def _list(self, r: httpx.Request, parent: str | None) -> httpx.Response:
        if self.status != 200:
            return err(self.status, "ErrorAccessDenied")
        self._immutable(r)
        rows = [
            {
                "id": fid,
                "displayName": f["displayName"],
                "parentFolderId": f["parent"],
                "childFolderCount": sum(1 for g in self.folders.values() if g["parent"] == fid),
                "totalItemCount": sum(1 for m in self.messages.values() if m["folder"] == fid),
            }
            for fid, f in self.folders.items()
            if f["parent"] == parent
        ]
        return httpx.Response(200, json={"value": rows})

    def _delta(self, r: httpx.Request) -> httpx.Response:
        self._immutable(r)
        assert "odata.maxpagesize" in r.headers.get("Prefer", "")
        fid = r.url.path.split("/")[-3]
        if fid not in self.folders:
            return err(404, "ErrorItemNotFound")
        q = parse_qs(urlparse(str(r.url)).query)
        token = int(q["$deltatoken"][0]) if "$deltatoken" in q else None
        if token is not None and token in self.expired:
            return err(410, "SyncStateNotFound")
        skip = int(q.get("$skiptoken", ["0"])[0])
        prev = self.snapshots[token] if token is not None else {}
        now = {k: (m["folder"], m["v"]) for k, m in self.messages.items() if m["folder"] == fid}
        changes: list[dict[str, Any]] = []
        for k, (folder, v) in sorted(now.items()):
            if prev.get(k) != (folder, v):
                m = self.messages[k]
                if k in prev and m.get("partial"):
                    # Like Exchange after a message is only read: just what changed.
                    changes.append({"id": k, "isRead": True})
                else:
                    changes.append(self._message(k))
        changes += [
            {"id": k, "@removed": {"reason": "deleted"}} for k in sorted(set(prev) - set(now))
        ]
        page = changes[skip : skip + PAGE_SIZE]
        base = f"{GRAPH_V1}/users/u1/mailFolders/{fid}/messages/delta"
        body: dict[str, Any] = {"value": page}
        if skip + PAGE_SIZE < len(changes):
            tok = f"&$deltatoken={token}" if token is not None else ""
            body["@odata.nextLink"] = f"{base}?$skiptoken={skip + PAGE_SIZE}{tok}"
        else:
            self.snapshots.append(now)
            body["@odata.deltaLink"] = f"{base}?$deltatoken={len(self.snapshots) - 1}"
        return httpx.Response(200, json=body)

    # -- calendars and contacts --------------------------------------------

    def _install_pim(self, router: respx.MockRouter) -> None:
        u = "/v1.0/users/u1"
        routes = [
            (rf"{u}/calendars$", self._calendars),
            (rf"{u}/calendar$", lambda r: httpx.Response(200, json={"name": "Calendar"})),
            (rf"{u}/calendars/(\w+)/events$", lambda r: self._listing(r, "event", 2)),
            (rf"{u}/calendars/(\w+)/events/(\w+)$", lambda r: self._in_folder(r, "event")),
            (rf"{u}/events/(\w+)$", lambda r: self._full(r, "event")),
            (rf"{u}/contactFolders/contacts$", self._contact_root),
            (rf"{u}/contactFolders$", lambda r: self._contact_children("cf0")),
            (
                rf"{u}/contactFolders/(\w+)/childFolders$",
                lambda r: self._contact_children(r.url.path.split("/")[-2]),
            ),
            (rf"{u}/contactFolders/(\w+)/contacts$", lambda r: self._listing(r, "contact", 2)),
            (rf"{u}/contactFolders/(\w+)/contacts/(\w+)$", lambda r: self._in_folder(r, "contact")),
            (rf"{u}/contacts$", lambda r: self._listing(r, "contact", None)),
            (rf"{u}/contacts/(\w+)$", lambda r: self._full(r, "contact")),
        ]
        routes += [
            (rf"{u}/todo/lists$", self._todo_lists),
            (rf"{u}/todo/lists/(\w+)/tasks$", self._todo_tasks),
            (rf"{u}/todo/lists/(\w+)/tasks/(\w+)$", self._todo_task),
            (rf"{u}/todo/lists/(\w+)/tasks/(\w+)/checklistItems$", self._steps),
        ]
        for pattern, handler in routes:
            router.get(path__regex=pattern).mock(side_effect=handler)

    def _todo_lists(self, r: httpx.Request) -> httpx.Response:
        if self.todo_status != 200:
            return err(self.todo_status, "ErrorAccessDenied")
        value = [
            {"id": k, "isOwner": True, "wellknownListName": "none"} | v
            for k, v in self.todo_lists.items()
        ]
        return httpx.Response(200, json={"value": value})

    def _task_json(self, key: str, expand: bool) -> dict[str, Any]:
        t = self.tasks[key]
        out: dict[str, Any] = {
            "@odata.etag": f'W/"{t["v"]}"',
            "id": key,
            "title": t["title"],
            "status": t["status"],
            "importance": t.get("importance", "normal"),
            "lastModifiedDateTime": f"2026-12-01T10:0{t['v']}:00Z",
            "dueDateTime": {"dateTime": "2026-12-10T00:00:00.0000000", "timeZone": "UTC"},
            "body": {"content": f"v{t['v']}", "contentType": "text"},
        }
        if expand:
            out["checklistItems"] = [{"id": "s1", "displayName": "Step", "isChecked": False}]
        return out

    def _todo_tasks(self, r: httpx.Request) -> httpx.Response:
        expand = "$expand" in r.url.params
        if expand and self.expand_refused:
            return err(400, "BadRequest")
        lid = r.url.path.split("/")[-2]
        value = [self._task_json(k, expand) for k, t in self.tasks.items() if t["list"] == lid]
        return httpx.Response(200, json={"value": value})

    def _steps(self, r: httpx.Request) -> httpx.Response:
        steps = self._task_json(r.url.path.split("/")[-2], True)["checklistItems"]
        return httpx.Response(200, json={"value": steps})

    def _todo_task(self, r: httpx.Request) -> httpx.Response:
        parts = r.url.path.split("/")
        t = self.tasks.get(parts[-1])
        if t is None or t["list"] != parts[-3]:
            return err(404, "ErrorItemNotFound")
        if "changeKey" in r.url.params.get("$select", ""):
            return err(400, "BadRequest")  # To Do tasks have none
        return httpx.Response(
            200, json={"id": parts[-1], "lastModifiedDateTime": f"2026-12-01T10:0{t['v']}:00Z"}
        )

    def _pim_denied(self, r: httpx.Request) -> httpx.Response | None:
        self._immutable(r)
        return err(self.pim_status, "ErrorAccessDenied") if self.pim_status != 200 else None

    def _calendars(self, r: httpx.Request) -> httpx.Response:
        if (denied := self._pim_denied(r)) is not None:
            return denied
        value = [
            {"id": k, "name": c["name"], "owner": {"address": c["owner"]}}
            for k, c in self.calendars.items()
        ]
        return httpx.Response(200, json={"value": value})

    def _contact_root(self, r: httpx.Request) -> httpx.Response:
        if (denied := self._pim_denied(r)) is not None:
            return denied
        if self.root_unreadable:
            return err(404, "ErrorItemNotFound")
        return httpx.Response(200, json={"id": "cf0", "displayName": "Contacts"})

    def _contact_children(self, parent: str) -> httpx.Response:
        value = [
            {"id": k, "displayName": f["displayName"]}
            for k, f in self.contact_folders.items()
            if f["parent"] == parent
        ]
        return httpx.Response(200, json={"value": value})

    def _store(self, kind: str) -> dict[str, dict[str, Any]]:
        return self.events if kind == "event" else self.contacts

    def _json(self, kind: str, key: str) -> dict[str, Any]:
        item = self._store(kind)[key]
        base = {
            "@odata.etag": f'W/"{item["v"]}"',
            "id": key,
            "changeKey": f"ck{item['v']}",
            "lastModifiedDateTime": "2026-12-01T10:00:00Z",
        }
        if kind == "event":
            return base | {
                "subject": item["subject"],
                "start": {"dateTime": "2026-12-04T09:00:00.0000000", "timeZone": "UTC"},
                "end": {"dateTime": "2026-12-04T09:30:00.0000000", "timeZone": "UTC"},
                "isAllDay": item.get("allDay", False),
                "organizer": {"emailAddress": {"name": "Ada", "address": "ada@x.test"}},
                "location": {"displayName": "Room 1"},
                "calendar": item["folder"],
            }
        return base | {
            "displayName": item["name"],
            "parentFolderId": item["folder"],
            "emailAddresses": [{"address": f"{key}@x.test"}],
            "mobilePhone": "+1 555 0100",
            "businessPhones": [],
        }

    def _listing(self, r: httpx.Request, kind: str, folder_at: int | None) -> httpx.Response:
        if (denied := self._pim_denied(r)) is not None:
            return denied
        fid = r.url.path.split("/")[-folder_at] if folder_at else "cf0"
        keys = [k for k, i in self._store(kind).items() if i["folder"] == fid]
        if "$select" in r.url.params:
            value = [{"id": k, "changeKey": f"ck{self._store(kind)[k]['v']}"} for k in keys]
        else:
            value = [self._json(kind, k) for k in keys]
        return httpx.Response(200, json={"value": value})

    def _in_folder(self, r: httpx.Request, kind: str) -> httpx.Response:
        self._immutable(r)
        parts = r.url.path.split("/")
        item = self._store(kind).get(parts[-1])
        if item is None or item["folder"] != parts[-3]:
            return err(404, "ErrorItemNotFound")
        return httpx.Response(200, json={"id": parts[-1], "changeKey": f"ck{item['v']}"})

    def _full(self, r: httpx.Request, kind: str) -> httpx.Response:
        self._immutable(r)
        key = r.url.path.split("/")[-1]
        if key not in self._store(kind):
            return err(404, "ErrorItemNotFound")
        self.full_gets.append(key)
        return httpx.Response(200, json=self._json(kind, key))

    def _mime(self, r: httpx.Request) -> httpx.Response:
        self._immutable(r)
        mid = r.url.path.split("/")[-2]
        m = self.messages.get(mid)
        if m is None:
            return err(404, "ErrorItemNotFound")
        return httpx.Response(
            200, content=f"Subject: {m['subject']}\r\n\r\nbody {mid} v{m['v']}".encode()
        )

    def _message(self, k: str) -> dict[str, Any]:
        m = self.messages[k]
        return {
            "id": k,
            "subject": m["subject"],
            "from": {"emailAddress": {"name": "Bob", "address": "bob@x.test"}},
            "toRecipients": [{"emailAddress": {"address": "ada@x.test"}}],
            "receivedDateTime": "2026-11-30T09:00:00Z",
            "lastModifiedDateTime": f"2026-11-30T09:0{m['v']}:00Z",
            "hasAttachments": False,
            "parentFolderId": m["folder"],
            "isRead": bool(m.get("partial")),
        }

    def _get(self, r: httpx.Request) -> httpx.Response:
        self._immutable(r)
        k = r.url.path.split("/")[-1]
        if k not in self.messages:
            return err(404, "ErrorItemNotFound")
        if "subject" in r.url.params.get("$select", ""):
            self.full_gets.append(k)
            return httpx.Response(200, json=self._message(k))
        return httpx.Response(200, json={"parentFolderId": self.messages[k]["folder"]})


def ctx(graph: GraphClient, **cfg: Any) -> ModuleContext:
    # Mail tests count every record: calendars and contacts only when asked.
    mail_only = {"include_calendar": False, "include_contacts": False, "include_tasks": False}
    return ModuleContext("t", ExchangeConfig(**(mail_only | cfg)), graph, structlog.get_logger())


MAILBOX = ProtectedObject("mailbox", "u1", "Ada")


async def run(
    graph: GraphClient, state: SyncState, **cfg: Any
) -> tuple[list[ItemVersion | GroupChange], SyncState]:
    out: list[ItemVersion | GroupChange] = []
    async for rec in ExchangeModule().backup(ctx(graph, **cfg), MAILBOX, state):
        if isinstance(rec, Checkpoint):
            state = rec.state
        else:
            out.append(rec)
    return out, state


def test_contract() -> None:
    assert_module_contract(ExchangeModule)
    perms = ExchangeModule().required_permissions(ExchangeConfig(), restore=False)
    assert perms == {
        "User.Read.All",
        "Mail.Read",
        "MailboxSettings.Read",
        "MailboxItem.Export.All",
        "Calendars.Read",
        "Contacts.Read",
        "Tasks.Read.All",
    }
    mail_only = ExchangeConfig(include_calendar=False, include_contacts=False, include_tasks=False)
    assert "Calendars.Read" not in ExchangeModule().required_permissions(mail_only, restore=False)
    assert ExchangeModule().optional_permissions(ExchangeConfig()) < perms
    restore = ExchangeModule().required_permissions(ExchangeConfig(), restore=True)
    assert restore == {
        "User.Read.All",
        "MailboxFolder.ReadWrite.All",
        "MailboxItem.ImportExport.All",
    }


@respx.mock
async def test_discover_mailboxes() -> None:
    box = FakeMailbox()
    box.install(respx.mock)
    m = ExchangeModule()
    async with GraphClient(StaticToken("t")) as g:
        found = [(o.external_id, o.metadata["type"]) async for o in m.discover(ctx(g))]
        assert found == [("u1", "user"), ("u2", "shared")]  # no guest, no mailbox-less, no room
        found = [
            o.external_id
            async for o in m.discover(
                ctx(g, include_shared_mailboxes=False, include_resource_mailboxes=True)
            )
        ]
        assert found == ["u1", "u5"]


@respx.mock
async def test_discover_denied_is_an_error() -> None:
    box = FakeMailbox()
    box.status = 403
    box.install(respx.mock)
    async with GraphClient(StaticToken("t"), max_retries=0) as g:
        with pytest.raises(ModuleError, match="Connect tenant"):
            [o async for o in ExchangeModule().discover(ctx(g))]


@respx.mock
async def test_first_backup_then_changes_moves_and_deletions() -> None:
    box = FakeMailbox()
    box.install(respx.mock)
    async with GraphClient(StaticToken("t")) as g:
        items, state = await run(g, SyncState())
        got = {i.item_key: i for i in items if isinstance(i, ItemVersion)}
        assert sorted(got) == ["m1", "m2", "m3", "m4", "m5"]  # junk left out by default
        assert got["m4"].path == "Inbox/Projects" and got["m5"].path == "Deleted Items"
        assert got["m1"].content == b"Subject: Hello\r\n\r\nbody m1 v1"
        assert got["m1"].metadata["from"] == "Bob <bob@x.test>"
        assert got["m1"].metadata["folder_id"] == "inbox"
        assert all("delta" in f for f in state.data["folders"].values())
        assert box.immutable_headers > 0

        # Nothing changed: nothing downloaded.
        items, state = await run(g, state)
        assert items == []

        box.messages["m1"]["v"] = 2  # edited (e.g. flagged)
        box.messages["m2"]["folder"] = "projects"  # moved
        del box.messages["m3"]  # hard-deleted
        box.messages["m4"]["folder"] = "junk"  # moved to a folder not backed up
        items, state = await run(g, state)
        versions = [(i.item_key, i.path, i.deleted) for i in items if isinstance(i, ItemVersion)]
        assert ("m1", "Inbox", False) in versions
        assert ("m2", "Inbox/Projects", False) in versions
        assert ("m3", "", True) in versions and ("m4", "", True) in versions
        assert not any(k == "m2" and d for k, _, d in versions)  # a move is not a deletion


@respx.mock
async def test_estimate_counts_folders_not_yet_backed_up() -> None:
    box = FakeMailbox()
    box.install(respx.mock)
    m = ExchangeModule()
    async with GraphClient(StaticToken("t")) as g:
        assert await m.estimate(ctx(g), MAILBOX, SyncState()) == 5  # junk not included
        _, state = await run(g, SyncState())
        assert await m.estimate(ctx(g), MAILBOX, state) == 0  # only changes from now on
        assert await m.estimate(ctx(g, include_junk_email=True), MAILBOX, state) == 1


@respx.mock
async def test_folder_rename_and_removal_are_group_changes() -> None:
    box = FakeMailbox()
    box.install(respx.mock)
    async with GraphClient(StaticToken("t")) as g:
        _, state = await run(g, SyncState())
        box.folders["projects"]["displayName"] = "Work"
        items, state = await run(g, state)
        assert items == [GroupChange("folder_id", "projects", path="Inbox/Work")]

        # A "/" in a name is not a level (R13): stored as a lookalike, and
        # restore splits the path back into the real names.
        box.folders["projects"]["displayName"] = "Work/2026"
        items, state = await run(g, state)
        [change] = items
        assert isinstance(change, GroupChange) and change.path == "Inbox/Work\u22152026"
        assert split_path(change.path) == ("Inbox", "Work/2026")
        assert split_path("") == ("Inbox",)
        del box.folders["projects"]
        items, state = await run(g, state)
        assert items == [GroupChange("folder_id", "projects", deleted=True)]
        assert "projects" not in state.data["folders"]

        # Turning on Junk Email backs it up from scratch.
        items, _ = await run(g, state, include_junk_email=True)
        assert [i.item_key for i in items if isinstance(i, ItemVersion)] == ["m6"]


@respx.mock
async def test_expired_delta_resyncs_and_interrupted_sync_resumes() -> None:
    box = FakeMailbox()
    box.install(respx.mock)
    async with GraphClient(StaticToken("t"), max_retries=0) as g:
        _, state = await run(g, SyncState())
        box.expired = set(range(len(box.snapshots)))
        items, _ = await run(g, state)
        assert sorted(i.item_key for i in items if isinstance(i, ItemVersion)) == [
            "m1",
            "m2",
            "m3",
            "m4",
            "m5",
        ]

        # Stop after the first page of Inbox: the saved state points at page two.
        agen = ExchangeModule().backup(ctx(g), MAILBOX, SyncState())
        state, seen = SyncState(), []
        async for rec in agen:
            if isinstance(rec, Checkpoint):
                state = rec.state
                if state.data["folders"].get("inbox", {}).get("next"):
                    break
            elif isinstance(rec, ItemVersion) and rec.path == "Inbox":
                seen.append(rec.item_key)
        await agen.aclose()
        assert seen == ["m1", "m2"]
        items, _ = await run(g, state)
        assert [i.item_key for i in items if isinstance(i, ItemVersion) and i.path == "Inbox"] == [
            "m3"
        ]


@pytest.mark.postgres
@respx.mock
async def test_engine_applies_folder_changes(db: Database, tmp_path: Path) -> None:
    box = FakeMailbox()
    box.install(respx.mock)
    repo = await Repository.init(
        FilesystemBackend(tmp_path),
        "pw",
        kdf=KdfParams.new(time_cost=1, memory_kib=8, parallelism=1),
    )
    async with db.session() as s:
        t = Tenant(tenant_id="t")
        r = RepositoryConfig(
            name="r", location=str(tmp_path), repo_id=repo.repo_id, passphrase_enc="x"
        )
        s.add_all([t, r])
        await s.flush()
        rows: list[ProtectedObjectRow] = await Catalog(s).sync_objects(
            t.id, "exchange", [MAILBOX], datetime.now(UTC)
        )
        engine = BackupEngine(db, repo, r.id)

    async def current() -> dict[str, tuple[str, bool, str]]:
        async with db.session() as s:
            res = await s.execute(
                select(
                    Item.item_key, ItemVersionRow.path, ItemVersionRow.deleted, ItemVersionRow.name
                )
                .join(Item, Item.id == ItemVersionRow.item_fk)
                .where(ItemVersionRow.valid_to.is_(None))
            )
            return {k: (p, d, n) for k, p, d, n in res.all()}

    m = ExchangeModule()
    async with GraphClient(StaticToken("t")) as g:
        first = await engine.backup_object(m, ctx(g), rows[0])
        assert first.error is None and first.stats.new == 5
        box.folders["projects"]["displayName"] = "Work"
        second = await engine.backup_object(m, ctx(g), rows[0])
        assert second.stats.changed == 1 and second.changes[0][1].path == "Inbox/Work"
        assert (await current())["m4"] == ("Inbox/Work", False, "Spec")
        del box.folders["projects"]
        del box.messages["m4"]
        third = await engine.backup_object(m, ctx(g), rows[0])
        assert third.stats.deleted == 1
        # The deletion marker keeps the last name and path.
        assert (await current())["m4"] == ("Inbox/Work", True, "Spec")
        del box.messages["m1"]
        await engine.backup_object(m, ctx(g), rows[0])
        assert (await current())["m1"] == ("Inbox", True, "Hello")

        # A new module version (a new storage format) re-stores without alerts once.
        class Newer(ExchangeModule):
            version = "9.9.9"

        box.folders["inbox"]["displayName"] = "Mail"
        fourth = await engine.backup_object(Newer(), ctx(g), rows[0])
        assert fourth.stats.changed > 0 and not fourth.track_changes and fourth.changes == []
        box.folders["inbox"]["displayName"] = "Inbox"
        fifth = await engine.backup_object(Newer(), ctx(g), rows[0])
        assert fifth.track_changes and fifth.changes
        # The saved delta links expire while m2 is deleted and m3 moves to a
        # folder that is backed up: the full re-listing cannot report the
        # deletion, so it is found by comparison; the move is not a deletion.
        box.expired = set(range(len(box.snapshots)))
        del box.messages["m2"]
        box.messages["m3"]["folder"] = "deleted"
        box.messages["m3"]["v"] = 2
        resynced = await engine.backup_object(m, ctx(g), rows[0])
        assert resynced.error is None, resynced.error
        now = await current()
        assert now["m2"][1] is True  # deleted
        assert now["m3"] == ("Deleted Items", False, "Lunch")
        assert now["m5"][1] is False  # still there, only re-listed


async def _restore_copies(db: Database, repo: Repository) -> dict[str, bytes | None]:
    from mailsafehouse.storage.repository import extra_ref

    async with db.session() as s:
        res = await s.execute(
            select(Item.item_key, ItemVersionRow.content)
            .join(Item, Item.id == ItemVersionRow.item_fk)
            .where(ItemVersionRow.valid_to.is_(None), ItemVersionRow.deleted.is_(False))
        )
        out: dict[str, bytes | None] = {}
        for key, content in res.all():
            ref = extra_ref(content, "fts")
            out[key] = b"".join([b async for b in repo.get_content(ref)]) if ref else None
        return out


@pytest.mark.postgres
@respx.mock
async def test_restore_copies_are_kept_for_every_message(db: Database, tmp_path: Path) -> None:
    box = FakeMailbox()
    box.install(respx.mock)
    repo = await Repository.init(
        FilesystemBackend(tmp_path),
        "pw",
        kdf=KdfParams.new(time_cost=1, memory_kib=8, parallelism=1),
    )
    async with db.session() as s:
        t = Tenant(tenant_id="t")
        r = RepositoryConfig(
            name="r", location=str(tmp_path), repo_id=repo.repo_id, passphrase_enc="x"
        )
        s.add_all([t, r])
        await s.flush()
        rows = await Catalog(s).sync_objects(t.id, "exchange", [MAILBOX], datetime.now(UTC))
    engine = BackupEngine(db, repo, r.id)
    m = ExchangeModule()
    async with GraphClient(StaticToken("t")) as g:
        # Without the export permission the backup still succeeds, with no copies.
        box.export_status = 403
        first = await engine.backup_object(m, ctx(g), rows[0])
        assert first.error is None and first.stats.new == 5 and first.extras == 0
        # Reported, not hidden: the run warns that these cannot be restored yet.
        assert first.extras_missing == 5 and "Update permissions" in (first.extras_error or "")
        assert set((await _restore_copies(db, repo)).values()) == {None}

        # Once allowed, the next run adds copies for messages backed up before.
        box.export_status = 200
        second = await engine.backup_object(m, ctx(g), rows[0])
        assert second.error is None and second.extras == 5 and second.stats.changed == 0
        assert second.extras_missing == 0 and second.extras_error is None
        copies = await _restore_copies(db, repo)
        assert copies["m1"] == b"FTS m1 v1" and None not in copies.values()
        assert box.immutable_headers > 0

        # Nothing new: no export requests; a changed message gets a new copy;
        # a moved folder keeps its copies.
        box.exported.clear()
        third = await engine.backup_object(m, ctx(g), rows[0])
        assert third.extras == 0 and box.exported == []
        box.messages["m1"]["v"] = 2
        box.folders["projects"]["displayName"] = "Work"
        fourth = await engine.backup_object(m, ctx(g), rows[0])
        assert fourth.stats.changed == 2 and box.exported == [["m1"]]
        copies = await _restore_copies(db, repo)
        assert copies["m1"] == b"FTS m1 v2" and copies["m4"] == b"FTS m4 v1"


def test_export_batches_split_by_count_and_size() -> None:
    from mailsafehouse.modules.exchange.module import EXPORT_MAX_BYTES, export_batches
    from mailsafehouse.modules.sdk import ExtraWanted

    small = [ExtraWanted(f"s{i}", 100) for i in range(45)]
    assert [len(b) for b in export_batches(small)] == [20, 20, 5]
    big = ExtraWanted("big", EXPORT_MAX_BYTES * 2)
    mixed = export_batches([small[0], big, small[1]])
    assert [[i.item_key for i in b] for b in mixed] == [["s0"], ["big"], ["s1"]]


def test_export_results_match_by_position_when_ids_differ() -> None:
    import base64

    from mailsafehouse.modules.exchange.module import exported
    from mailsafehouse.modules.sdk import ExtraWanted

    log = ModuleContext("t", ExchangeConfig(), None, structlog.get_logger())  # type: ignore[arg-type]
    batch = [ExtraWanted("a", 1), ExtraWanted("b", 1), ExtraWanted("c", 1)]
    data = base64.b64encode(b"x").decode()
    results = [
        {"itemId": "A", "data": data},
        {"itemId": "B", "error": {}},
        {"itemId": "C", "data": data},
    ]
    assert exported(batch, results, log) == [("a", b"x"), ("c", b"x")]
    same = [{"itemId": "c", "data": data}, {"itemId": "zzz", "data": data}]
    assert exported(batch, same, log) == [("c", b"x")]


@respx.mock
async def test_partial_delta_update_keeps_the_message_details() -> None:
    """A message that was only read comes back from the delta as just isRead."""
    box = FakeMailbox()
    box.install(respx.mock)
    async with GraphClient(StaticToken("t")) as g:
        _, state = await run(g, SyncState())
        box.full_gets.clear()
        box.messages["m1"] |= {"v": 2, "partial": True}
        items, state = await run(g, state)
        (m1,) = [i for i in items if isinstance(i, ItemVersion)]
        assert box.full_gets == ["m1"]
        assert m1.name == "Hello"
        assert m1.metadata["from"] == "Bob <bob@x.test>"
        assert m1.metadata["received"] == "2026-11-30T09:00:00Z"
        assert m1.metadata["read"] is True
        assert m1.modified_at is not None


def test_change_keys_match_without_the_export_header() -> None:
    """Seen on a real tenant: the export API's key is Graph's with an 8-byte header."""
    from mailsafehouse.modules.exchange.module import same_change_key

    ours = "pCc+EnZYUUyhvghc0qxi4wABLGTRdw=="
    assert same_change_key(ours, "DwAAABYAAACkJz4SdlhRTKG+CFzSrGLjAAEsZNF3")
    assert same_change_key(ours, ours)
    assert not same_change_key(ours, "DwAAABYAAACkJz4SdlhRTKG+CFzSrGLjAAEsZNF4")
    assert not same_change_key("k1", "k2")


def test_export_change_keys_are_compared_and_logged() -> None:
    """N06: whether an export is of the stored version is logged, not acted on yet."""
    import base64

    from structlog.testing import capture_logs

    from mailsafehouse.modules.exchange.module import exported
    from mailsafehouse.modules.sdk import ExtraWanted

    log = ModuleContext("t", ExchangeConfig(), None, structlog.get_logger())  # type: ignore[arg-type]
    batch = [ExtraWanted("e1", 1, "k1"), ExtraWanted("e2", 1, "k2"), ExtraWanted("m1", 1)]
    data = base64.b64encode(b"x").decode()
    results = [
        {"itemId": "e1", "changeKey": "k1", "data": data},
        {"itemId": "e2", "changeKey": "k9", "data": data},
        {"itemId": "m1", "changeKey": "kx", "data": data},
    ]
    with capture_logs() as logs:
        assert len(exported(batch, results, log)) == 3  # all kept
    events = {e["event"]: e for e in logs}
    assert events["exchange.export_change_key_differs"]["item"] == "e2"
    assert (
        events["exchange.export_change_keys"]["same"],
        events["exchange.export_change_keys"]["differ"],
    ) == (1, 1)


def test_content_blobs_include_extra_copies() -> None:
    from mailsafehouse.storage.repository import content_blobs

    assert content_blobs(None) == []
    assert content_blobs(
        {"blobs": ["a"], "size": 1, "extra": {"fts": {"blobs": ["b", "c"], "size": 2}}}
    ) == [
        "a",
        "b",
        "c",
    ]


def test_read_message_html_and_attachments() -> None:
    from email.message import EmailMessage

    from mailsafehouse.core.mailview import html_to_text, read_message

    msg = EmailMessage()
    msg["Subject"] = "Café report"
    msg["From"] = "Bob <bob@x.test>"
    msg["To"] = "ada@x.test"
    msg.set_content("plain fallback")
    msg.add_alternative(
        "<html><head><style>p{}</style><script>alert(1)</script></head>"
        "<body><p>Hello&nbsp;Ada,</p><p>See <b>attached</b>.</p><img src='https://evil.test/x'></body></html>",
        subtype="html",
    )
    msg.add_attachment(b"%PDF-1.7 data", maintype="application", subtype="pdf", filename="q3.pdf")
    view = read_message(msg.as_bytes())
    assert view.subject == "Café report" and view.sender == "Bob <bob@x.test>"
    assert view.body == "plain fallback\n" and not view.body_was_html
    assert view.attachments == [
        {"filename": "q3.pdf", "content_type": "application/pdf", "size": 13}
    ]

    html_only = EmailMessage()
    html_only["Subject"] = "x"
    html_only.set_content("<p>Hi&nbsp;there</p><script>bad()</script><p>Bye</p>", subtype="html")
    view = read_message(html_only.as_bytes())
    assert view.body_was_html and view.body == "Hi there\n\nBye"
    assert "bad()" not in html_to_text("<script>bad()</script>")


def test_read_state_and_flag_are_part_of_a_version() -> None:
    from mailsafehouse.modules.exchange.module import message_metadata

    base = {"subject": "x", "isRead": False, "flag": {"flagStatus": "notFlagged"}}
    unread = message_metadata(base, "f")
    assert unread["read"] is False and "flag" not in unread
    read = message_metadata({**base, "isRead": True, "flag": {"flagStatus": "flagged"}}, "f")
    assert read["read"] is True and read["flag"] == "flagged"
    assert unread != read  # a change of either is a new version, with a new restore copy


# -- calendars and contacts ----------------------------------------------------

ADA = ProtectedObject("mailbox", "u1", "Ada", {"mail": "ada@x.test"})


class FakeCatalog:
    """What the catalog would hold: current items' metadata by key."""

    def __init__(self) -> None:
        self.items: dict[str, dict[str, Any]] = {}

    def apply(self, records: list[ItemVersion | GroupChange]) -> None:
        for rec in records:
            if isinstance(rec, GroupChange):
                if rec.deleted:
                    self.items = {
                        k: m for k, m in self.items.items() if m.get(rec.key) != rec.value
                    }
            elif rec.deleted:
                self.items.pop(rec.item_key, None)
            else:
                self.items[rec.item_key] = rec.metadata

    async def current(self, field: str, value: str) -> dict[str, dict[str, Any]]:
        return {k: m for k, m in self.items.items() if m.get(field) == value}


async def pim_run(
    graph: GraphClient, state: SyncState, catalog: FakeCatalog, **cfg: Any
) -> tuple[list[ItemVersion | GroupChange], SyncState]:
    c = ctx(graph, **({"include_calendar": True, "include_contacts": True} | cfg))
    c.current_items = catalog.current
    out: list[ItemVersion | GroupChange] = []
    async for rec in ExchangeModule().backup(c, ADA, state):
        if isinstance(rec, Checkpoint):
            state = rec.state
        else:
            out.append(rec)
    catalog.apply(out)
    return out, state


def pim(records: list[ItemVersion | GroupChange]) -> dict[str, ItemVersion]:
    return {
        r.item_key: r
        for r in records
        if isinstance(r, ItemVersion) and r.item_type in ("event", "contact")
    }


@respx.mock
async def test_calendars_and_contacts_first_backup() -> None:
    box = FakeMailbox()
    box.install(respx.mock)
    async with GraphClient(StaticToken("t")) as g:
        out, state = await pim_run(g, SyncState(), FakeCatalog())

    items = pim(out)
    assert set(items) == {"e1", "e2", "e3", "c1", "c2", "c3"}  # not Bob's shared calendar
    assert items["e1"].path == "Calendar" and items["e3"].path == "Holidays"
    assert items["c1"].path == "Contacts"
    assert items["c3"].path == "Contacts/Family/Cousins"
    assert items["e1"].metadata["start"] == "2026-12-04T09:00:00Z"
    assert items["e1"].metadata["organizer"] == "ada@x.test"
    assert items["e1"].metadata["location"] == "Room 1"
    assert items["e3"].metadata["all_day"] is True
    assert items["c2"].metadata["mail"] == "c2@x.test"
    assert items["c2"].metadata["phone"] == "+1 555 0100"
    assert items["c2"].name == "Mum"
    content = json.loads(items["e1"].content)  # type: ignore[arg-type]
    assert content["subject"] == "Standup" and "@odata.etag" not in content
    assert state.data["calendars"] == {"cal1": "Calendar", "cal2": "Holidays"}
    assert state.data["contact_folders"]["cf2"] == "Contacts/Family/Cousins"
    assert "folders" in state.data  # mail state kept alongside
    assert box.full_gets == []  # a first backup lists full items


@respx.mock
async def test_calendars_and_contacts_changes() -> None:
    box = FakeMailbox()
    box.install(respx.mock)
    catalog = FakeCatalog()
    async with GraphClient(StaticToken("t")) as g:
        _, state = await pim_run(g, SyncState(), catalog)

        # Nothing changed: listing only, nothing fetched, nothing stored.
        out, state = await pim_run(g, state, catalog)
        assert pim(out) == {} and box.full_gets == []

        box.events["e1"]["v"] = 2  # edited
        box.events["e4"] = {"folder": "cal2", "subject": "Trip", "v": 1}  # new
        del box.events["e2"]  # deleted
        box.contacts["c3"]["folder"] = "cf1"  # moved to another backed-up folder
        del box.contacts["c1"]  # deleted
        box.contact_folders["cf1"]["displayName"] = "Relatives"  # renamed
        out, state = await pim_run(g, state, catalog)

    items = pim(out)
    assert set(items) == {"e1", "e4", "e2", "c1", "c3"}
    assert items["e2"].deleted and items["c1"].deleted
    assert not items["e1"].deleted and items["e1"].metadata["change_key"] == "ck2"
    assert not items["c3"].deleted and items["c3"].metadata["folder_id"] == "cf1"
    assert sorted(box.full_gets) == ["c3", "e1", "e4"]
    renames = [r for r in out if isinstance(r, GroupChange)]
    assert GroupChange("folder_id", "cf1", path="Contacts/Relatives") in renames
    assert state.data["contact_folders"]["cf1"] == "Contacts/Relatives"
    assert "c3" in catalog.items and "c1" not in catalog.items


@respx.mock
async def test_removed_calendar_and_settings() -> None:
    box = FakeMailbox()
    box.install(respx.mock)
    catalog = FakeCatalog()
    async with GraphClient(StaticToken("t")) as g:
        _, state = await pim_run(g, SyncState(), catalog)
        del box.calendars["cal2"]
        box.events.pop("e3")
        out, state = await pim_run(g, state, catalog)
        assert GroupChange("folder_id", "cal2", deleted=True) in out
        assert "cal2" not in state.data["calendars"]

        out, _ = await pim_run(g, SyncState(), FakeCatalog(), include_contacts=False)
        assert {r.item_type for r in pim(out).values()} == {"event"}


@respx.mock
async def test_calendar_access_denied() -> None:
    box = FakeMailbox()
    box.install(respx.mock)
    box.pim_status = 403
    async with GraphClient(StaticToken("t")) as g:
        with pytest.raises(ModuleError, match=r"Calendars\.Read"):
            await pim_run(g, SyncState(), FakeCatalog())


def test_item_types_and_metadata() -> None:
    from mailsafehouse.modules.exchange.items import contact_metadata, event_metadata

    types = {t.id for t in ExchangeModule().item_types()}
    assert types == {"message", "event", "contact", "task"}
    meta = event_metadata(
        {
            "start": {"dateTime": "2026-12-04T09:00:00", "timeZone": "Pacific Standard Time"},
            "type": "seriesMaster",
            "isCancelled": True,
        },
        "cal1",
    )
    # 09:00 in Los Angeles is 17:00 UTC.
    assert meta["start"] == "2026-12-04T17:00:00Z" and meta["recurring"] and meta["cancelled"]
    all_day = event_metadata(
        {
            "isAllDay": True,
            "start": {"dateTime": "2027-01-01T00:00:00.0000000", "timeZone": "UTC"},
            "end": {"dateTime": "2027-01-02T00:00:00.0000000", "timeZone": "UTC"},
        },
        "cal1",
    )
    assert (all_day["start"], all_day["end"]) == ("2027-01-01", "2027-01-02")  # days, not instants
    assert contact_metadata({"homePhones": ["123"]}, "cf0")["phone"] == "123"


@respx.mock
async def test_default_contacts_without_the_folder_id() -> None:
    box = FakeMailbox()
    box.root_unreadable = True
    box.contacts["c4"] = {"folder": "cf0", "name": "Dee", "v": 1}
    box.install(respx.mock)
    catalog = FakeCatalog()
    async with GraphClient(StaticToken("t")) as g:
        out, state = await pim_run(g, SyncState(), catalog, include_calendar=False)
        assert set(pim(out)) == {"c1", "c2", "c3", "c4"}
        assert pim(out)["c1"].path == "Contacts"
        del box.contacts["c1"]
        out, state = await pim_run(g, state, catalog, include_calendar=False)
    assert pim(out)["c1"].deleted


@pytest.mark.postgres
@respx.mock
async def test_engine_backs_up_calendars_and_contacts(db: Database, tmp_path: Path) -> None:
    box = FakeMailbox()
    box.install(respx.mock)
    repo = await Repository.init(
        FilesystemBackend(tmp_path),
        "pw",
        kdf=KdfParams.new(time_cost=1, memory_kib=8, parallelism=1),
    )
    async with db.session() as s:
        t = Tenant(tenant_id="t")
        r = RepositoryConfig(
            name="r", location=str(tmp_path), repo_id=repo.repo_id, passphrase_enc="x"
        )
        s.add_all([t, r])
        await s.flush()
        rows = await Catalog(s).sync_objects(t.id, "exchange", [ADA], datetime.now(UTC))
        engine = BackupEngine(db, repo, r.id)

    m = ExchangeModule()
    async with GraphClient(StaticToken("t")) as g:
        c = ctx(g, include_calendar=True, include_contacts=True)
        first = await engine.backup_object(m, c, rows[0])
        assert first.error is None, first.error
        assert first.stats.new == 5 + 3 + 3  # mail, own events, contacts

        # Unchanged: the catalog's change keys match, nothing is fetched.
        second = await engine.backup_object(m, c, rows[0])
        assert second.stats.new == second.stats.changed == second.stats.deleted == 0
        assert box.full_gets == []

        box.events["e1"]["v"] = 2
        del box.contacts["c2"]
        third = await engine.backup_object(m, c, rows[0])
        assert (third.stats.changed, third.stats.deleted) == (1, 1)
        assert box.full_gets == ["e1"]


@pytest.mark.postgres
@respx.mock
async def test_new_repository_gets_every_item(db: Database, tmp_path: Path) -> None:
    """R03: a job moved to another repository copies everything there."""
    box = FakeMailbox()
    box.install(respx.mock)
    kdf = KdfParams.new(time_cost=1, memory_kib=8, parallelism=1)
    repo_a = await Repository.init(FilesystemBackend(tmp_path / "a"), "pw", kdf=kdf)
    repo_b = await Repository.init(FilesystemBackend(tmp_path / "b"), "pw", kdf=kdf)
    async with db.session() as s:
        t = Tenant(tenant_id="t")
        a = RepositoryConfig(name="a", location="a", repo_id=repo_a.repo_id, passphrase_enc="x")
        b = RepositoryConfig(name="b", location="b", repo_id=repo_b.repo_id, passphrase_enc="x")
        s.add_all([t, a, b])
        await s.flush()
        rows = await Catalog(s).sync_objects(t.id, "exchange", [ADA], datetime.now(UTC))
    obj = rows[0]

    async def current() -> list[ItemVersionRow]:
        async with db.session() as s:
            return list(
                (
                    await s.execute(
                        select(ItemVersionRow)
                        .join(Item, Item.id == ItemVersionRow.item_fk)
                        .where(
                            Item.protected_object_fk == obj.id,
                            ItemVersionRow.valid_to.is_(None),
                            ~ItemVersionRow.deleted,
                        )
                    )
                ).scalars()
            )

    m = ExchangeModule()
    async with GraphClient(StaticToken("t")) as g:
        c = ctx(g, include_calendar=True, include_contacts=True)
        first = await BackupEngine(db, repo_a, a.id).backup_object(m, c, obj)
        assert first.error is None, first.error
        stored = len(await current())

        # Deleted between the last backup into A and the first into B.
        gone = next(iter(box.messages))
        del box.messages[gone]
        del box.contacts["c2"]
        into_b = BackupEngine(db, repo_b, b.id)
        moved = await into_b.backup_object(m, c, obj)
        assert moved.error is None, moved.error
        assert (moved.stats.new, moved.stats.changed, moved.stats.deleted) == (0, 0, 2)
        assert moved.stats.unchanged == stored - 2
        now = await current()
        assert len(now) == stored - 2
        assert {v.repository_fk for v in now} == {b.id}
        # Restore copies too (the fake exports only mail).
        assert moved.extras_missing == first.extras_missing - 1
        # Nothing was reported as changed in the tenant but the deletions.
        assert {change for change, _ in moved.changes} == {"deleted"}

        # From then on, B is backed up incrementally.
        again = await into_b.backup_object(m, c, obj)
        assert again.error is None, again.error
        assert again.stats.new == again.stats.changed == again.stats.deleted == 0
        assert {v.id for v in await current()} == {v.id for v in now}


# -- tasks -------------------------------------------------------------------


def tasks_of(records: list[ItemVersion | GroupChange]) -> dict[str, ItemVersion]:
    return {r.item_key: r for r in records if isinstance(r, ItemVersion) and r.item_type == "task"}


@respx.mock
async def test_tasks_backup() -> None:
    box = FakeMailbox()
    box.install(respx.mock)
    catalog = FakeCatalog()
    async with GraphClient(StaticToken("t")) as g:
        out, state = await pim_run(g, SyncState(), catalog, include_tasks=True)
        tasks = tasks_of(out)
        # Not "Flagged email" (mirrors mail) nor Bob's shared list.
        assert set(tasks) == {"t1", "t2", "t3"}
        assert tasks["t1"].path == "Tasks" and tasks["t3"].path == "Groceries"
        assert tasks["t1"].name == "File taxes"
        assert tasks["t2"].metadata["completed"] is True
        assert tasks["t1"].metadata["due"] == "2026-12-10"
        content = json.loads(tasks["t1"].content)  # type: ignore[arg-type]
        assert content["checklistItems"][0]["displayName"] == "Step"
        assert state.data["task_lists"] == {"l1": "Tasks", "l2": "Groceries"}

        box.tasks["t3"]["list"] = "l1"  # moved to another list
        del box.tasks["t2"]
        box.todo_lists["l2"]["displayName"] = "Shopping"
        box.expand_refused = True  # steps read task by task then
        out, state = await pim_run(g, state, catalog, include_tasks=True)
        tasks = tasks_of(out)
        assert tasks["t2"].deleted and not tasks["t3"].deleted
        assert tasks["t3"].path == "Tasks"
        steps = json.loads(tasks["t1"].content)["checklistItems"]  # type: ignore[arg-type]
        assert [x["displayName"] for x in steps] == ["Step"]
        assert GroupChange("folder_id", "l2", path="Shopping") in out


@respx.mock
async def test_tasks_where_to_do_is_unavailable() -> None:
    box = FakeMailbox()
    box.install(respx.mock)
    box.todo_status = 403
    shared = ProtectedObject("mailbox", "u1", "Help desk", {"mail": "ada@x.test", "type": "shared"})
    async with GraphClient(StaticToken("t")) as g:
        c = ctx(g, include_tasks=True)
        c.current_items = FakeCatalog().current
        # A shared mailbox without To Do: no tasks, no error.
        records = [r async for r in ExchangeModule().backup(c, shared, SyncState())]
        assert not tasks_of([r for r in records if not isinstance(r, Checkpoint)])
        # A user's mailbox refusing access: the permission is missing.
        with pytest.raises(ModuleError, match=r"Tasks\.Read\.All"):
            await pim_run(g, SyncState(), FakeCatalog(), include_tasks=True)
