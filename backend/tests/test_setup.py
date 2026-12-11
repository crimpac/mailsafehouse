"""Setup wizard: device code sign-in and app registration provisioning.

A small stateful fake of Entra's device code endpoints and the Graph
directory calls the provisioner makes stands in for Microsoft.
"""

import json
import uuid
from typing import Any

import httpx
import pytest
import respx
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from sqlalchemy import select

from mailsafehouse.auth.entra import EntraSettings
from mailsafehouse.core import settings_store
from mailsafehouse.core.services import app_key_context
from mailsafehouse.db.models import AppPurpose, AppRegistration, Tenant
from mailsafehouse.db.session import Database
from mailsafehouse.graph.auth import StaticToken
from mailsafehouse.setup import connect
from mailsafehouse.setup.certs import new_certificate
from mailsafehouse.setup.devicecode import DeviceCodeClient, DeviceCodeError
from mailsafehouse.setup.provision import GRAPH_APP_ID, role_id
from tests.helpers import admin_client

LOGIN = "https://login.microsoftonline.com/organizations/oauth2/v2.0"
GRAPH = "https://graph.microsoft.com/v1.0"
TENANT = "11111111-2222-3333-4444-555555555555"
ME = "aaaaaaaa-0000-0000-0000-000000000001"
GRAPH_ROLES = {
    "User.Read.All": "r-user",
    "Files.ReadWrite.All": "r-files",
    "Mail.Read": "r-mail",
    "Sites.Read.All": "r-sites",
}
GRAPH_SCOPES = {
    "openid": "s-openid",
    "profile": "s-profile",
    "email": "s-email",
    "User.Read": "s-me",
}


class FakeEntra:
    """Device code endpoints plus the Graph calls the provisioner makes."""

    def __init__(self) -> None:
        self.pending_polls = 1
        self.token_error: dict[str, Any] | None = None
        self.forbid = False
        graph_sp = {
            "id": "sp-graph",
            "appId": GRAPH_APP_ID,
            "appRoles": [{"id": i, "value": v} for v, i in GRAPH_ROLES.items()],
            "oauth2PermissionScopes": [{"id": i, "value": v} for v, i in GRAPH_SCOPES.items()],
        }
        self.apps: dict[str, dict[str, Any]] = {}
        self.sps: dict[str, dict[str, Any]] = {"sp-graph": graph_sp}
        self.assignments: list[dict[str, Any]] = []
        self.grants: list[dict[str, Any]] = []

    # --- device code ---
    def devicecode(self, request: httpx.Request) -> httpx.Response:
        assert b"Application.ReadWrite.All" in request.content
        return httpx.Response(
            200,
            json={
                "device_code": "dc-secret",
                "user_code": "ABCD-EFGH",
                "verification_uri": "https://microsoft.com/devicelogin",
                "interval": 0,
                "expires_in": 900,
            },
        )

    def token(self, request: httpx.Request) -> httpx.Response:
        assert b"dc-secret" in request.content
        if self.token_error:
            return httpx.Response(400, json=self.token_error)
        if self.pending_polls:
            self.pending_polls -= 1
            return httpx.Response(400, json={"error": "authorization_pending"})
        return httpx.Response(200, json={"access_token": "delegated", "token_type": "Bearer"})

    # --- graph ---
    def graph(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer delegated"
        path = request.url.path.removeprefix("/v1.0/")
        q = dict(request.url.params)
        body = json.loads(request.content) if request.content else None
        m = request.method
        if self.forbid and m != "GET":
            return httpx.Response(
                403,
                json={
                    "error": {
                        "code": "Authorization_RequestDenied",
                        "message": "Insufficient privileges",
                    }
                },
            )
        ok = lambda data=None, code=200: httpx.Response(code, json=data)  # noqa: E731
        if path == "organization":
            return ok(
                {
                    "value": [
                        {
                            "id": TENANT,
                            "displayName": "Contoso",
                            "verifiedDomains": [{"name": "contoso.com", "isDefault": True}],
                        }
                    ]
                }
            )
        if path == "me":
            return ok({"id": ME, "userPrincipalName": "admin@contoso.com"})
        if path == "applications" and m == "GET":
            assert request.headers["consistencylevel"] == "eventual"
            tag = q["$filter"].split("'")[1]
            return ok({"value": [a for a in self.apps.values() if tag in a["tags"]]})
        if path == "applications" and m == "POST":
            oid = str(uuid.uuid4())
            app = {**body, "id": oid, "appId": str(uuid.uuid4())}
            self.apps[oid] = app
            return ok(app, 201)
        if path.startswith("applications/") and m == "PATCH":
            self.apps[path.split("/")[1]].update(body)
            return httpx.Response(204)
        if path == "servicePrincipals" and m == "GET":
            app_id = q["$filter"].split("'")[1]
            return ok({"value": [s for s in self.sps.values() if s["appId"] == app_id]})
        if path == "servicePrincipals" and m == "POST":
            sp = {**body, "id": f"sp-{uuid.uuid4()}"}
            self.sps[sp["id"]] = sp
            return ok(sp, 201)
        parts = path.split("/")
        if parts[0] == "servicePrincipals" and len(parts) == 2 and m == "PATCH":
            self.sps[parts[1]].update(body)
            return httpx.Response(204)
        if parts[0] == "servicePrincipals" and parts[2:] == ["appRoleAssignedTo"]:
            if m == "POST":
                a = {**body, "id": str(uuid.uuid4())}
                self.assignments.append(a)
                return ok(a, 201)
            return ok({"value": [a for a in self.assignments if a["resourceId"] == parts[1]]})
        if parts[0] == "servicePrincipals" and parts[2] == "appRoleAssignments":
            if m == "DELETE":
                self.assignments = [a for a in self.assignments if a["id"] != parts[3]]
                return httpx.Response(204)
            return ok({"value": [a for a in self.assignments if a["principalId"] == parts[1]]})
        if path == "oauth2PermissionGrants" and m == "GET":
            return ok({"value": self.grants})
        if path == "oauth2PermissionGrants" and m == "POST":
            g = {**body, "id": "grant-1"}
            self.grants.append(g)
            return ok(g, 201)
        if path.startswith("oauth2PermissionGrants/") and m == "PATCH":
            self.grants[0].update(body)
            return httpx.Response(204)
        raise AssertionError(f"unexpected {m} {path}")

    def app(self, purpose: str) -> dict[str, Any]:
        return next(a for a in self.apps.values() if f"s365b:{purpose}" in a["tags"])

    def sp_of(self, purpose: str) -> dict[str, Any]:
        app_id = self.app(purpose)["appId"]
        return next(s for s in self.sps.values() if s["appId"] == app_id)

    def granted(self, purpose: str) -> set[str]:
        sp = self.sp_of(purpose)["id"]
        names = {i: v for v, i in GRAPH_ROLES.items()}
        return {names[a["appRoleId"]] for a in self.assignments if a["principalId"] == sp}


@pytest.fixture
def entra() -> Any:
    fake = FakeEntra()
    with respx.mock(assert_all_called=False) as mock:
        mock.post(f"{LOGIN}/devicecode").mock(side_effect=fake.devicecode)
        mock.post(f"{LOGIN}/token").mock(side_effect=fake.token)
        mock.route(host="graph.microsoft.com").mock(side_effect=fake.graph)
        yield fake


def test_certificate_matches_key() -> None:
    c = new_certificate("Mail Safehouse – Test")  # noqa: RUF001 - non-ASCII CN on purpose
    cert = x509.load_pem_x509_certificate(c.certificate_pem.encode())
    key = serialization.load_pem_private_key(c.private_key_pem.encode(), None)
    assert cert.public_key().public_numbers() == key.public_key().public_numbers()  # type: ignore[union-attr]
    assert (c.not_after - cert.not_valid_before_utc).days >= 364


async def test_device_code_errors(entra: FakeEntra) -> None:
    client = DeviceCodeClient()
    code = await client.start()
    assert code.user_code == "ABCD-EFGH"
    assert await client.poll(code.device_code) is None
    entra.token_error = {
        "error": "access_denied",
        "error_codes": [53003],
        "error_description": "AADSTS53003: Access has been blocked",
    }
    with pytest.raises(DeviceCodeError, match="Conditional Access"):
        await client.poll(code.device_code)
    await client.aclose()


async def _connect(c: httpx.AsyncClient) -> dict[str, Any]:
    r = await c.post("/api/v1/setup/tenant/connect")
    assert r.status_code == 200, r.text
    assert r.json()["state"]["user_code"] == "ABCD-EFGH"
    assert (await c.post("/api/v1/setup/tenant/poll")).json()["state"]["status"] == "waiting"
    assert (await c.post("/api/v1/setup/tenant/poll")).json()["state"]["status"] == "provisioning"
    await connect.wait_for_provisioning()
    out: dict[str, Any] = (await c.get("/api/v1/setup/tenant")).json()
    return out


pg = pytest.mark.postgres


@pg
async def test_connect_tenant_end_to_end(db: Database, entra: FakeEntra) -> None:
    kw = {"credential_factory": lambda tenant, app: StaticToken("app-only")}
    async with admin_client(db, **kw) as (c, services):
        await c.put(
            "/api/v1/modules/fake", json={"enabled": True, "config": {"include_archive": True}}
        )
        plan = {p["purpose"]: p for p in (await c.get("/api/v1/setup/tenant")).json()["plan"]}
        assert plan["backup"]["permissions"] == ["Mail.Read", "User.Read.All"]

        view = await _connect(c)
        assert view["state"]["status"] == "done", view["state"]
        assert all(s["status"] == "done" for s in view["state"]["steps"]), view["state"]["steps"]
        assert view["state"]["admin_upn"] == "admin@contoso.com"
        apps = {a["purpose"]: a for a in view["tenant"]["apps"]}
        assert set(apps) == {"backup", "restore", "notifications", "signin"}
        assert apps["backup"]["permissions"] == ["Mail.Read", "User.Read.All"]

        # In "Entra": exactly the needed application permissions, consented.
        assert entra.granted("backup") == {"Mail.Read", "User.Read.All"}
        assert entra.granted("restore") == {"Mail.Read", "User.Read.All", "Files.ReadWrite.All"}
        assert entra.granted("signin") == set()
        # Mail.Send is scoped in Exchange, never granted tenant-wide in Entra.
        assert entra.granted("notifications") == set()
        signin, signin_sp = entra.app("signin"), entra.sp_of("signin")
        assert signin["web"]["redirectUris"] == ["https://backup.test/api/v1/auth/entra/callback"]
        assert {r["value"] for r in signin["appRoles"]} >= {"S365B.Admin", "S365B.Auditor"}
        assert signin_sp["appRoleAssignmentRequired"] is True
        assert "HideApp" in entra.sp_of("backup")["tags"]
        assert entra.grants[0]["scope"] == "openid profile email User.Read"
        assert any(
            a["principalId"] == ME and a["appRoleId"] == role_id("S365B.Admin")
            for a in entra.assignments
        )

        # Stored: private keys encrypted and matching the uploaded certificate.
        async with db.session() as s:
            tenant = (await s.execute(select(Tenant))).scalar_one()
            assert (tenant.tenant_id, tenant.default_domain) == (TENANT, "contoso.com")
            rows = {a.purpose: a for a in (await s.execute(select(AppRegistration))).scalars()}
            backup = rows[AppPurpose.BACKUP]
            key_pem = services.secrets.decrypt(backup.private_key_enc, app_key_context(backup))
            assert (
                b"PRIVATE KEY" in key_pem and b"PRIVATE KEY" not in backup.private_key_enc.encode()
            )
            uploaded = entra.app("backup")["keyCredentials"][0]["key"]
            der = x509.load_pem_x509_certificate(backup.certificate_pem.encode()).public_bytes(
                serialization.Encoding.DER
            )
            import base64

            assert base64.b64decode(uploaded) == der
            entra_cfg = await settings_store.load(s, EntraSettings)
        assert entra_cfg.enabled and entra_cfg.client_id == rows[AppPurpose.SIGNIN].client_id
        assert (await c.get("/api/v1/system")).json()["tenant_connected"] is True

        # Re-run after disabling the archive option: same apps, permission removed,
        # and the certificate in use stays registered next to the new one.
        first_cert = entra.app("backup")["keyCredentials"][0]["key"]
        assert len(entra.app("backup")["keyCredentials"]) == 1
        await c.put("/api/v1/modules/fake", json={"config": {"include_archive": False}})
        entra.pending_polls = 1
        view = await _connect(c)
        assert view["state"]["status"] == "done"
        assert len(entra.apps) == 4
        keys = [k["key"] for k in entra.app("backup")["keyCredentials"]]
        assert len(keys) == 2 and keys[1] == first_cert and keys[0] != first_cert
        assert entra.granted("backup") == {"User.Read.All"}
        assert len([a for a in entra.assignments if a["principalId"] == ME]) == 1


@pg
async def test_connect_failures_are_explained(db: Database, entra: FakeEntra) -> None:
    async with admin_client(db) as (c, _):
        entra.forbid = True
        view = await _connect(c)
        assert view["state"]["status"] == "failed"
        assert "Global Administrator" in view["state"]["message"]
        assert any(s["status"] == "failed" for s in view["state"]["steps"])

        # Blocked device code: reported without starting provisioning.
        await c.post("/api/v1/setup/tenant/connect")
        entra.token_error = {"error": "access_denied", "error_codes": [53003]}
        r = await c.post("/api/v1/setup/tenant/poll")
        assert r.json()["state"]["status"] == "failed"
        assert "Conditional Access" in r.json()["state"]["message"]
        r = await c.post("/api/v1/setup/tenant/cancel")
        assert r.json()["state"]["status"] == "idle"


@pg
async def test_provisioning_cut_short_by_a_restart_can_be_started_again(db: Database) -> None:
    from tests.helpers import make_services

    services = make_services(db)
    state = connect.ConnectState(
        status="provisioning",
        steps=[connect.Step(key="backup", label="Backup app", status="running")],
    )
    async with db.session() as s:
        await settings_store.save(s, state)
    assert await connect.recover_interrupted(services)
    after = await connect.load_state(services)
    assert after.status == "failed" and "restarted" in after.message
    assert after.steps[0].status == "failed"
    assert not await connect.recover_interrupted(services)  # nothing left to do
