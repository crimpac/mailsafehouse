import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
import structlog

from mailsafehouse.core.catalog import Catalog
from mailsafehouse.core.engine import BackupEngine
from mailsafehouse.db.models import ProtectedObjectRow, RepositoryConfig, Tenant
from mailsafehouse.db.session import Database
from mailsafehouse.graph import GraphClient
from mailsafehouse.graph.auth import StaticToken
from mailsafehouse.graph.client import GRAPH_V1
from mailsafehouse.modules.entra import EntraModule
from mailsafehouse.modules.entra.module import normalise
from mailsafehouse.modules.sdk import (
    Checkpoint,
    EmptyConfig,
    ItemVersion,
    ModuleContext,
    ModuleError,
    ProtectedObject,
    SyncState,
)
from mailsafehouse.modules.testing import assert_module_contract
from mailsafehouse.storage import FilesystemBackend, Repository
from mailsafehouse.storage.crypto import KdfParams


def test_contract() -> None:
    assert_module_contract(EntraModule)
    m = EntraModule()
    assert m.required_permissions(EmptyConfig(), restore=False) >= {"Directory.Read.All"}
    assert m.required_permissions(EmptyConfig(), restore=True) == set()


def test_normalise_is_stable() -> None:
    a = {"b": 1, "a": [1, 2], "@odata.context": "x", "@odata.type": "#microsoft.graph.user"}
    b = {"@odata.type": "#microsoft.graph.user", "a": [1, 2], "b": 1}
    assert normalise(a) == normalise(b)
    assert b"@odata.context" not in normalise(a)


def test_normalise_ignores_list_order() -> None:
    # Graph returns e.g. a user's licence plans in any order: not a change.
    plans = [{"service": "exchange", "id": 2}, {"service": "sharepoint", "id": 1}]
    a = {"principal": {"assignedPlans": plans, "proxyAddresses": ["b", "a"]}}
    b = {"principal": {"assignedPlans": plans[::-1], "proxyAddresses": ["a", "b"]}}
    assert normalise(a) == normalise(b)
    assert normalise(a) != normalise({"principal": {"assignedPlans": plans[:1]}})


class FakeTenant:
    """A tiny directory served through respx."""

    def __init__(self) -> None:
        self.users: list[dict[str, Any]] = [
            {
                "id": "u1",
                "displayName": "Ada",
                "userPrincipalName": "ada@x.test",
                "accountEnabled": True,
            },
            {
                "id": "u2",
                "displayName": "Bob",
                "userPrincipalName": "bob@x.test",
                "accountEnabled": True,
            },
        ]
        self.groups = [{"id": "g1", "displayName": "Staff"}]
        self.members = {"g1": [{"@odata.type": "#microsoft.graph.user", "id": "u2"}, {"id": "u1"}]}
        self.ca_status = 200
        self.roles_status = 200

    def install(self, router: respx.MockRouter) -> None:
        def page(values: list[Any], status: int = 200, code: str = "") -> httpx.Response:
            if status != 200:
                return httpx.Response(
                    status, json={"error": {"code": code, "message": "nope " + code}}
                )
            return httpx.Response(200, json={"@odata.context": "ctx", "value": values})

        router.get(f"{GRAPH_V1}/users").mock(side_effect=lambda r: page(self.users))
        router.get(f"{GRAPH_V1}/groups").mock(side_effect=lambda r: page(self.groups))
        router.get(url__regex=rf"{GRAPH_V1}/groups/(\w+)/members").mock(
            side_effect=lambda r: page(self.members.get(r.url.path.split("/")[-2], []))
        )
        router.get(url__regex=rf"{GRAPH_V1}/groups/\w+/owners").mock(side_effect=lambda r: page([]))
        router.get(f"{GRAPH_V1}/identity/conditionalAccess/policies").mock(
            side_effect=lambda r: page(
                [{"id": "p1", "displayName": "MFA", "state": "enabled"}],
                self.ca_status,
                "AadPremiumLicenseRequired",
            )
        )
        router.get(f"{GRAPH_V1}/identity/conditionalAccess/namedLocations").mock(
            side_effect=lambda r: page([])
        )
        router.get(f"{GRAPH_V1}/policies/authenticationStrengthPolicies").mock(
            side_effect=lambda r: page(
                [
                    {"id": "s1", "policyType": "builtIn"},
                    {"id": "s2", "displayName": "Mine", "policyType": "custom"},
                ]
            )
        )
        router.get(f"{GRAPH_V1}/roleManagement/directory/roleDefinitions").mock(
            side_effect=lambda r: page(
                [{"id": "r1", "displayName": "Global Administrator", "isBuiltIn": True}],
                self.roles_status,
                "Authorization_RequestDenied",
            )
        )


def ctx(graph: GraphClient) -> ModuleContext:
    return ModuleContext("t", EmptyConfig(), graph, structlog.get_logger())


async def run(
    module: EntraModule, graph: GraphClient, cat: str, state: SyncState
) -> tuple[list[ItemVersion], SyncState]:
    items: list[ItemVersion] = []
    async for rec in module.backup(ctx(graph), ProtectedObject("category", cat, cat), state):
        if isinstance(rec, Checkpoint):
            state = rec.state
        else:
            items.append(rec)
    return items, state


@respx.mock
async def test_snapshot_links_and_deletions() -> None:
    tenant = FakeTenant()
    tenant.install(respx.mock)
    m = EntraModule()
    async with GraphClient(StaticToken("t")) as g:
        cats = [o.external_id async for o in m.discover(ctx(g))]
        assert "users" in cats and "conditional_access" in cats

        users, state = await run(m, g, "users", SyncState())
        assert [u.name for u in users] == ["Ada", "Bob"]
        assert users[0].metadata == {"userPrincipalName": "ada@x.test", "accountEnabled": True}
        assert state.data == {"seen": {"users": ["u1", "u2"]}}

        groups, _ = await run(m, g, "groups", SyncState())
        body = json.loads(groups[0].content)  # type: ignore[arg-type]
        assert [x["id"] for x in body["_members"]] == ["u1", "u2"]  # sorted: order is not a change
        assert body["_owners"] == []

        tenant.users.pop(0)
        users, state = await run(m, g, "users", state)
        assert [(u.item_key, u.deleted) for u in users] == [("u2", False), ("u1", True)]
        assert state.data["seen"]["users"] == ["u2"]


@respx.mock
async def test_unlicensed_feature_is_skipped_not_deleted() -> None:
    tenant = FakeTenant()
    tenant.install(respx.mock)
    m = EntraModule()
    async with GraphClient(StaticToken("t")) as g:
        items, state = await run(m, g, "conditional_access", SyncState())
        assert {i.item_key for i in items} == {"p1", "s2"}  # built-in strengths not stored
        tenant.ca_status = 403
        items, state = await run(m, g, "conditional_access", state)
        assert not any(i.deleted for i in items)
        assert state.data["seen"]["ca_policies"] == ["p1"]


@respx.mock
async def test_missing_permission_is_an_error() -> None:
    tenant = FakeTenant()
    tenant.roles_status = 403
    tenant.install(respx.mock)
    async with GraphClient(StaticToken("t"), max_retries=0) as g:
        with pytest.raises(ModuleError, match="Re-run Connect tenant"):
            await run(EntraModule(), g, "roles", SyncState())


@pytest.mark.postgres
@respx.mock
async def test_unchanged_snapshot_adds_no_versions(db: Database, tmp_path: Path) -> None:
    FakeTenant().install(respx.mock)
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
            t.id, "entra", [ProtectedObject("category", "users", "Users")], datetime.now(UTC)
        )
        engine = BackupEngine(db, repo, r.id)
    async with GraphClient(StaticToken("t")) as g:
        first = await engine.backup_object(EntraModule(), ctx(g), rows[0])
        second = await engine.backup_object(EntraModule(), ctx(g), rows[0])
    assert first.error is None and first.stats.new == 2
    assert second.stats.new == 0 and second.stats.unchanged == 2 and second.stats.changed == 0
