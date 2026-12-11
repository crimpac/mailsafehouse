"""Setup wizard: one sign-in kept for at most 30 minutes, read first, apply last."""

import asyncio
import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
import respx
from sqlalchemy import select, text

from mailsafehouse.db.models import AppRegistration
from mailsafehouse.db.session import Database
from mailsafehouse.graph.auth import StaticToken
from mailsafehouse.setup import connect, wizard
from tests.helpers import admin_client, make_services
from tests.test_setup import LOGIN, ME, FakeEntra

pg = pytest.mark.postgres

SKUS = [
    {
        "skuPartNumber": "O365_BUSINESS_PREMIUM",
        "consumedUnits": 12,
        "capabilityStatus": "Enabled",
        "servicePlans": [
            {"servicePlanName": "EXCHANGE_S_STANDARD", "appliesTo": "User"},
            {"servicePlanName": "SHAREPOINTSTANDARD", "appliesTo": "User"},
        ],
    },
    {
        "skuPartNumber": "EXCHANGEDESKLESS",
        "consumedUnits": 3,
        "capabilityStatus": "Enabled",
        "servicePlans": [{"servicePlanName": "EXCHANGE_S_DESKLESS", "appliesTo": "User"}],
    },
    {"skuPartNumber": "UNUSED", "consumedUnits": 0, "servicePlans": []},
]


class WizardEntra(FakeEntra):
    """Adds the read-only calls the wizard makes, and records them."""

    def __init__(self) -> None:
        super().__init__()
        self.expires_in = 3600
        self.writes: list[str] = []

    def token(self, request: httpx.Request) -> httpx.Response:
        resp = super().token(request)
        if resp.status_code == 200:
            body = json.loads(resp.content)
            return httpx.Response(200, json={**body, "expires_in": self.expires_in})
        return resp

    def graph(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/v1.0/")
        if request.method != "GET":
            self.writes.append(f"{request.method} {path}")
        if path == "subscribedSkus":
            return httpx.Response(200, json={"value": SKUS})
        if path == "me" and "$select" in request.url.params:
            return httpx.Response(
                200,
                json={
                    "id": ME,
                    "displayName": "Ada Admin",
                    "userPrincipalName": "admin@contoso.com",
                    "mail": "ada@contoso.com",
                },
            )
        if path == "users":
            assert request.headers["consistencylevel"] == "eventual"
            assert "displayName:gra" in request.url.params["$search"]
            return httpx.Response(
                200,
                json={
                    "value": [
                        {
                            "id": "u-1",
                            "displayName": "Grace Hopper",
                            "userPrincipalName": "grace@contoso.com",
                            "mail": "grace@contoso.com",
                        }
                    ]
                },
            )
        return super().graph(request)


@pytest.fixture
def wentra() -> Iterator[WizardEntra]:
    fake = WizardEntra()
    with respx.mock(assert_all_called=False) as mock:
        mock.post(f"{LOGIN}/devicecode").mock(side_effect=fake.devicecode)
        mock.post(f"{LOGIN}/token").mock(side_effect=fake.token)
        mock.route(host="graph.microsoft.com").mock(side_effect=fake.graph)
        yield fake


@pytest.fixture(autouse=True)
def _no_session() -> Iterator[None]:
    connect._drop_session()
    yield
    connect._drop_session()


async def _sign_in(c: httpx.AsyncClient) -> dict[str, Any]:
    r = await c.post("/api/v1/setup/wizard/sign-in")
    assert r.status_code == 200, r.text
    assert r.json()["state"]["mode"] == "wizard"
    assert (await c.post("/api/v1/setup/tenant/poll")).json()["state"]["status"] == "waiting"
    state: dict[str, Any] = (await c.post("/api/v1/setup/tenant/poll")).json()["state"]
    assert state["status"] == "signed_in", state
    return state


def test_workloads_from_service_plans() -> None:
    assert wizard._workloads(SKUS[0]["servicePlans"]) == (True, True)  # type: ignore[arg-type]
    assert wizard._workloads(SKUS[1]["servicePlans"]) == (True, False)  # type: ignore[arg-type]
    # Office for the web is not SharePoint storage.
    assert wizard._workloads([{"servicePlanName": "SHAREPOINTWAC"}]) == (False, False)
    assert wizard._workloads([{"servicePlanName": "ONEDRIVE_BASIC"}]) == (False, True)


@pg
async def test_wizard_reads_first_and_creates_only_on_apply(
    db: Database, wentra: WizardEntra
) -> None:
    kw = {"credential_factory": lambda tenant, app: StaticToken("app-only")}
    async with admin_client(db, **kw) as (c, _services):
        before = datetime.now(UTC)
        state = await _sign_in(c)
        deadline = datetime.fromisoformat(state["session_expires_at"])
        assert timedelta(minutes=29) < deadline - before <= timedelta(minutes=30, seconds=5)
        assert not connect._tasks and not wentra.apps  # signed in, nothing created

        view = (await c.get("/api/v1/setup/wizard")).json()
        assert view["state"]["status"] == "signed_in"
        assert datetime.fromisoformat(view["server_time"]) < deadline

        found = (await c.post("/api/v1/setup/wizard/discover")).json()
        assert found["organization"] == "Contoso" and found["domains"] == ["contoso.com"]
        assert found["admin_email"] == "ada@contoso.com"
        assert [(lic["sku"], lic["in_use"]) for lic in found["licences"]] == [
            ("O365_BUSINESS_PREMIUM", 12),
            ("EXCHANGEDESKLESS", 3),
        ]
        assert found["existing_apps"] == []
        choices = (await c.get("/api/v1/setup/wizard")).json()["choices"]
        assert choices["recipients"] == ["ada@contoso.com"]  # pre-filled
        assert choices["discovery"]["organization"] == "Contoso"

        people = (await c.get("/api/v1/setup/wizard/people", params={"q": "gra"})).json()
        assert [p["upn"] for p in people] == ["grace@contoso.com"]
        grace = {**people[0], "role": "restore_operator"}
        r = await c.put(
            "/api/v1/setup/wizard/choices",
            json={
                "modules": ["fake"],
                "alert_method": "smtp",
                "recipients": ["ada@contoso.com", " ops@contoso.com "],
                "people": [grace],
            },
        )
        assert r.status_code == 200, r.text
        plan = {a["purpose"]: a for a in r.json()["plan"]}
        assert plan["backup"]["permissions"] == ["User.Read.All"]  # the fake module's
        saved = r.json()["choices"]
        assert saved["recipients"] == ["ada@contoso.com", "ops@contoso.com"]
        assert saved["people"][0]["role"] == "restore_operator"
        bad = await c.put("/api/v1/setup/wizard/choices", json={"recipients": ["nope"]})
        assert bad.status_code == 422
        assert wentra.writes == []  # still nothing changed in the tenant

        r = await c.post("/api/v1/setup/wizard/apply")
        assert r.status_code == 200, r.text
        assert r.json()["state"]["status"] == "provisioning"
        assert connect._session is None  # the token went to the provisioning only
        await connect.wait_for_provisioning()
        assert (await c.get("/api/v1/setup/wizard")).json()["state"]["status"] == "done"
        assert len(wentra.apps) == 4 and wentra.writes
        assert wentra.granted("backup") == {"User.Read.All"}
        modules = {m["id"]: m for m in (await c.get("/api/v1/modules")).json()}
        assert modules["fake"]["enabled"] is True
        async with db.session() as s:
            assert len((await s.execute(select(AppRegistration))).scalars().all()) == 4

        # The session is over: no more reading the tenant with it.
        assert (await c.post("/api/v1/setup/wizard/discover")).status_code == 409

        # The token never reached the database (settings, audit log).
        async with db.session() as s:
            dumped = (
                await s.execute(
                    text(
                        "select coalesce(string_agg(value::text, ' '), '') from setting"
                        " union all select coalesce(string_agg(details::text, ' '), '')"
                        " from audit_log"
                    )
                )
            ).scalars()
            assert all("delegated" not in row for row in dumped)


@pg
async def test_session_ends_after_its_time_and_keeps_choices(
    db: Database, wentra: WizardEntra
) -> None:
    async with admin_client(db) as (c, _):
        await _sign_in(c)
        await c.post("/api/v1/setup/wizard/discover")
        assert connect._session is not None
        connect._session.expires_at = datetime.now(UTC) - timedelta(seconds=1)

        view = (await c.get("/api/v1/setup/wizard")).json()
        assert view["state"]["status"] == "idle"
        assert view["state"]["message"] == connect.SESSION_ENDED
        assert view["choices"]["discovery"]["organization"] == "Contoso"
        assert connect._session is None
        r = await c.get("/api/v1/setup/wizard/people", params={"q": "gra"})
        assert r.status_code == 409 and "Sign in again" in r.json()["detail"]
        assert (await c.post("/api/v1/setup/wizard/apply")).status_code == 409


@pg
async def test_apply_needs_a_few_minutes_left(db: Database, wentra: WizardEntra) -> None:
    async with admin_client(db) as (c, _):
        assert (await c.put("/api/v1/modules/other", json={"enabled": True})).status_code == 200
        await _sign_in(c)
        await c.put("/api/v1/setup/wizard/choices", json={"modules": ["fake"]})
        assert connect._session is not None
        connect._session.expires_at = datetime.now(UTC) + timedelta(minutes=1)
        r = await c.post("/api/v1/setup/wizard/apply")
        assert r.status_code == 409 and "Too little time" in r.json()["detail"]
        assert connect._session is None and not wentra.apps
        assert (await c.get("/api/v1/setup/wizard")).json()["state"]["status"] == "idle"
        # Refused, so the modules are as they were.
        modules = {m["id"]: m["enabled"] for m in (await c.get("/api/v1/modules")).json()}
        assert modules == {"fake": False, "other": True}


@pg
async def test_discover_keeps_the_modules_already_running(
    db: Database, wentra: WizardEntra
) -> None:
    async with admin_client(db) as (c, _):
        assert (await c.put("/api/v1/modules/other", json={"enabled": True})).status_code == 200
        await _sign_in(c)
        await c.post("/api/v1/setup/wizard/discover")
        view = (await c.get("/api/v1/setup/wizard")).json()
        assert view["choices"]["modules"] == ["other"]


@pg
async def test_session_is_shorter_when_the_token_is(db: Database, wentra: WizardEntra) -> None:
    wentra.expires_in = 600
    async with admin_client(db) as (c, _):
        before = datetime.now(UTC)
        state = await _sign_in(c)
        left = datetime.fromisoformat(state["session_expires_at"]) - before
        assert timedelta(minutes=7) < left <= timedelta(minutes=8, seconds=5)


@pg
async def test_cancel_drops_the_session(db: Database, wentra: WizardEntra) -> None:
    async with admin_client(db) as (c, _):
        await _sign_in(c)
        r = await c.post("/api/v1/setup/tenant/cancel")
        assert r.json()["state"]["status"] == "idle"
        assert connect._session is None


@pg
async def test_restart_while_signed_in_asks_to_sign_in_again(db: Database) -> None:
    services = make_services(db)
    async with db.session() as s:
        from mailsafehouse.core import settings_store

        await settings_store.save(
            s,
            connect.ConnectState(
                status="signed_in",
                mode="wizard",
                session_expires_at=datetime.now(UTC) + timedelta(minutes=20),
            ),
        )
        await settings_store.save(s, wizard.WizardChoices(recipients=["ada@contoso.com"]))
    assert await connect.recover_interrupted(services)  # this process has no token
    after = await connect.load_state(services)
    assert after.status == "idle" and after.message == connect.SESSION_RESTARTED
    assert (await wizard.load(services)).recipients == ["ada@contoso.com"]


@pg
async def test_progress_never_reports_the_signed_in_state_again(
    db: Database, wentra: WizardEntra, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Provisioning once read the state back before Apply had saved it, and its
    progress reports then wrote ``signed_in`` over ``provisioning``: the page saw
    a sign-in without a session and said it had ended."""
    saved: list[str] = []
    real_save = connect._save

    async def slow_save(services: Any, state: connect.ConnectState) -> None:
        await asyncio.sleep(0.02)  # let a background task run first
        saved.append(state.status)
        await real_save(services, state)

    monkeypatch.setattr(connect, "_save", slow_save)
    kw = {"credential_factory": lambda tenant, app: StaticToken("app-only")}
    async with admin_client(db, **kw) as (c, _):
        await _sign_in(c)
        await c.post("/api/v1/setup/wizard/discover")
        saved.clear()
        r = await c.post("/api/v1/setup/wizard/apply")
        assert r.status_code == 200 and r.json()["state"]["status"] == "provisioning"
        assert (await c.post("/api/v1/setup/tenant/poll")).json()["state"]["status"] in (
            "provisioning",
            "done",
        )
        await asyncio.gather(*connect._tasks)
        assert set(saved) == {"provisioning", "done"}, saved
        assert (await c.get("/api/v1/setup/wizard")).json()["state"]["status"] == "done"
