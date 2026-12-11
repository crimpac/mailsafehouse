import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
import respx
import structlog

from mailsafehouse.core.catalog import Catalog
from mailsafehouse.core.engine import BackupEngine
from mailsafehouse.core.services import repo_passphrase_context
from mailsafehouse.db.models import RepositoryConfig, Tenant
from mailsafehouse.db.session import Database
from mailsafehouse.graph import GraphClient
from mailsafehouse.graph.auth import StaticToken
from mailsafehouse.modules.entra import EntraModule
from mailsafehouse.modules.sdk import EmptyConfig, ModuleContext, ProtectedObject
from mailsafehouse.storage import FilesystemBackend, Repository
from mailsafehouse.storage.crypto import KdfParams
from tests.helpers import admin_client
from tests.test_entra import FakeTenant

pytestmark = pytest.mark.postgres


async def test_browse_point_in_time_versions_changes(db: Database, tmp_path: Path) -> None:
    tenant = FakeTenant()
    router = respx.mock(assert_all_called=False)
    tenant.install(router)
    async with admin_client(db) as (c, services), router:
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
            rows = await Catalog(s).sync_objects(
                t.id, "entra", [ProtectedObject("category", "users", "Users")], datetime.now(UTC)
            )
            obj_id = rows[0].id
        engine = BackupEngine(db, repo, r.id)
        ctx = ModuleContext(
            "t", EmptyConfig(), GraphClient(StaticToken("t")), structlog.get_logger()
        )

        res = await engine.backup_object(EntraModule(), ctx, rows[0])
        assert res.error is None, res.error
        first = datetime.now(UTC)
        tenant.users[1]["displayName"] = "Robert"
        tenant.users.pop(0)
        await engine.backup_object(EntraModule(), ctx, rows[0])
        await ctx.graph.aclose()

        page = (await c.get("/api/v1/browse/objects")).json()
        objs = page["objects"]
        assert page["total"] == len(objs)
        # The count is stored after each backup.
        users = next(o for o in objs if o["id"] == obj_id)
        assert (users["display_name"], users["items"], users["module_name"]) == (
            "Users",
            1,
            "entra",  # entra is not in the test registry
        )
        assert users["last_backup_at"] is not None
        backed = (await c.get("/api/v1/browse/objects", params={"backed_up": True})).json()
        assert [o["id"] for o in backed["objects"]] == [obj_id]
        found = (await c.get("/api/v1/browse/objects", params={"q": "user"})).json()
        assert [o["display_name"] for o in found["objects"]] == ["Users"]
        none = (await c.get("/api/v1/browse/objects", params={"q": "100%_"})).json()
        assert none == {"total": 0, "objects": []}
        one = (await c.get("/api/v1/browse/objects", params={"limit": 1, "offset": 1})).json()
        assert one["total"] == page["total"] and len(one["objects"]) == min(1, page["total"] - 1)
        assert (await c.get(f"/api/v1/browse/objects/{obj_id}")).json()["items"] == 1
        assert (await c.get("/api/v1/browse/objects/999999")).status_code == 404
        areas = (await c.get("/api/v1/browse/areas")).json()
        assert areas == [{"module_id": "entra", "module_name": "entra", "objects": page["total"]}]

        now = (await c.get(f"/api/v1/browse/objects/{obj_id}/items")).json()
        assert [i["name"] for i in now["items"]] == ["Robert"] and now["paths"] == {"Users": 1}
        then = (
            await c.get(f"/api/v1/browse/objects/{obj_id}/items", params={"at": first.isoformat()})
        ).json()
        assert [i["name"] for i in then["items"]] == ["Ada", "Bob"]
        # Sort by a metadata key, either way; search matches metadata values too.
        items = f"/api/v1/browse/objects/{obj_id}/items"
        when = first.isoformat()
        desc = (await c.get(items, params={"at": when, "sort": "-userPrincipalName"})).json()
        assert [i["name"] for i in desc["items"]] == ["Bob", "Ada"]
        asc = (await c.get(items, params={"at": when, "sort": "userPrincipalName"})).json()
        assert [i["name"] for i in asc["items"]] == ["Ada", "Bob"]
        by_mail = (await c.get(items, params={"at": when, "q": "bob@x"})).json()
        assert [i["name"] for i in by_mail["items"]] == ["Bob"]
        assert (await c.get(items, params={"sort": "x;drop"})).status_code == 422
        found = (await c.get(f"/api/v1/browse/objects/{obj_id}/items", params={"q": "rob"})).json()
        assert found["total"] == 1
        with_deleted = (
            await c.get(f"/api/v1/browse/objects/{obj_id}/items", params={"include_deleted": True})
        ).json()
        assert [(i["item_key"], i["deleted"]) for i in with_deleted["items"]] == [
            ("u1", True),
            ("u2", False),
        ]

        changes = (
            await c.get(
                f"/api/v1/browse/objects/{obj_id}/changes", params={"since": first.isoformat()}
            )
        ).json()
        assert sorted((x["change"], x["name"]) for x in changes) == [
            ("changed", "Robert"),
            ("deleted", "Ada"),
        ]
        changed = next(x for x in changes if x["change"] == "changed")
        assert changed["previous_version_id"]

        versions = (await c.get(f"/api/v1/browse/items/{changed['item_id']}/versions")).json()
        assert [v["name"] for v in versions] == ["Robert", "Bob"]
        old = await c.get(f"/api/v1/browse/versions/{changed['previous_version_id']}/content")
        assert old.status_code == 200 and old.headers["cache-control"] == "no-store"
        assert json.loads(old.content)["displayName"] == "Bob"
        assert (await c.get("/api/v1/browse/versions/999999/content")).status_code == 404
