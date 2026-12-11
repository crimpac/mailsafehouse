import asyncio
import time
from typing import Any

import pyotp
import pytest
from sqlalchemy import select

from mailsafehouse.auth import local, passwords, totp
from mailsafehouse.auth.entra import role_from_claims
from mailsafehouse.auth.local import LocalAuthSettings
from mailsafehouse.core import settings_store
from mailsafehouse.db.models import AuditLog, Event, UserAccount, UserRole
from mailsafehouse.db.session import Database
from tests.helpers import (
    PASSWORD,
    admin_client,
    api_client,
    bootstrap_admin,
    code_for,
    login_local,
    make_services,
)

# --- unit -------------------------------------------------------------------------


def test_totp_rejects_replay_and_wrong_codes() -> None:
    secret = totp.new_secret()
    now = time.time()
    code = pyotp.TOTP(secret).at(now)
    step = totp.verify(secret, code, None, now=now)
    assert step is not None
    assert totp.verify(secret, code, step, now=now) is None  # replay
    assert totp.verify(secret, "000000" if code != "000000" else "111111", None, now=now) is None
    assert totp.verify(secret, "abc", None, now=now) is None


def test_password_policy() -> None:
    with pytest.raises(passwords.PasswordPolicyError):
        passwords.check_policy("short", "admin")
    with pytest.raises(passwords.PasswordPolicyError):
        passwords.check_policy("breakglass-is-my-password", "breakglass")
    passwords.check_policy("correct horse battery staple", "admin")


def test_recovery_codes_are_single_use() -> None:
    codes, hashes = passwords.generate_recovery_codes()
    remaining = passwords.use_recovery_code(hashes, codes[3].upper())
    assert remaining is not None and len(remaining) == len(hashes) - 1
    assert passwords.use_recovery_code(remaining, codes[3]) is None


def test_role_mapping_most_privileged_wins() -> None:
    assert role_from_claims({"roles": ["S365B.Auditor", "S365B.Operator"]}) is UserRole.OPERATOR
    assert role_from_claims({"roles": ["Something.Else"]}) is None
    assert role_from_claims({}) is None


def test_network_allow_list() -> None:
    cfg = LocalAuthSettings(allowed_networks=["10.0.0.0/8", " 192.168.1.5 "])
    assert cfg.allowed_networks == ["10.0.0.0/8", "192.168.1.5/32"]
    assert cfg.allows("10.2.3.4") and cfg.allows("192.168.1.5")
    assert not cfg.allows("8.8.8.8") and not cfg.allows(None)
    assert LocalAuthSettings().allows("8.8.8.8")


# --- break-glass flow ---------------------------------------------------------------

pg = pytest.mark.postgres


@pg
async def test_bootstrap_requires_setup_token(db: Database) -> None:
    services = make_services(db)
    async with api_client(services) as c:
        assert (await c.get("/api/v1/auth/options")).json() == {
            "entra_enabled": False,
            "bootstrap_required": True,
        }
        r = await c.post(
            "/api/v1/auth/bootstrap",
            json={"setup_token": "guess", "username": "x1x", "password": PASSWORD},
        )
        assert r.status_code == 403
        await bootstrap_admin(services, c)
        assert (await c.get("/api/v1/auth/options")).json()["bootstrap_required"] is False
        # Bootstrap is closed once an admin exists.
        r = await c.post(
            "/api/v1/auth/bootstrap",
            json={"setup_token": "x", "username": "y1y", "password": PASSWORD},
        )
        assert r.status_code == 409


@pg
async def test_local_login_session_csrf_logout(db: Database) -> None:
    services = make_services(db)
    async with api_client(services) as c:
        enrol = await bootstrap_admin(services, c)
        assert (await c.get("/api/v1/auth/session")).status_code == 401
        csrf = await login_local(c, "breakglass", enrol["totp_secret"])
        me = (await c.get("/api/v1/auth/session")).json()
        assert me["break_glass"] is True and me["role"] == "admin"

        # State-changing requests need the CSRF header.
        del c.headers["X-CSRF-Token"]
        assert (await c.put("/api/v1/modules/fake", json={"enabled": True})).status_code == 403
        c.headers["X-CSRF-Token"] = csrf
        assert (await c.put("/api/v1/modules/fake", json={"enabled": True})).status_code == 200

        assert (await c.post("/api/v1/auth/logout")).status_code == 204
        assert (await c.get("/api/v1/auth/session")).status_code == 401

    async with db.session() as s:
        events = [e.type for e in (await s.execute(select(Event))).scalars()]
        actions = [a.action for a in (await s.execute(select(AuditLog))).scalars()]
    assert "breakglass_login" in events
    assert {"auth.login.local", "module.update", "auth.logout"} <= set(actions)


@pg
async def test_code_replay_and_lockout(db: Database) -> None:
    services = make_services(db)
    async with api_client(services) as c:
        enrol = await bootstrap_admin(services, c)
        code = code_for(enrol["totp_secret"])
        body = {"username": "breakglass", "password": PASSWORD, "code": code}
        assert (await c.post("/api/v1/auth/local/login", json=body)).status_code == 200
        r = await c.post("/api/v1/auth/local/login", json=body)  # replayed code
        assert r.status_code == 401 and "already used" in r.json()["detail"]
        # With a wrong password, the same code says nothing about either.
        r = await c.post(
            "/api/v1/auth/local/login", json={**body, "password": "wrong-password-xyz"}
        )
        assert r.status_code == 401 and "already used" not in r.json()["detail"]

        bad = {
            "username": "breakglass",
            "password": "wrong-password-xyz",
            "code": code_for(enrol["totp_secret"], 1),
        }
        for _ in range(5):
            await c.post("/api/v1/auth/local/login", json=bad)
        r = await c.post(
            "/api/v1/auth/local/login", json={**body, "code": enrol["recovery_codes"][0]}
        )
        assert r.status_code == 401 and "locked" in r.json()["detail"]
    async with db.session() as s:
        assert "login_lockout" in [e.type for e in (await s.execute(select(Event))).scalars()]


@pg
async def test_recovery_code_login_alerts(db: Database) -> None:
    services = make_services(db)
    async with api_client(services) as c:
        enrol = await bootstrap_admin(services, c)
        body = {"username": "breakglass", "password": PASSWORD, "code": enrol["recovery_codes"][0]}
        assert (await c.post("/api/v1/auth/local/login", json=body)).status_code == 200
        assert (await c.post("/api/v1/auth/local/login", json=body)).status_code == 401  # used up
    async with db.session() as s:
        ev = [e for e in (await s.execute(select(Event))).scalars() if e.type == "breakglass_login"]
        assert ev[0].body["recovery_codes_left"] == 9


@pg
async def test_network_restriction_and_self_lockout_guard(db: Database) -> None:
    async with admin_client(db) as (c, services):
        # The test client connects from 127.0.0.1: refusing that would lock us out.
        r = await c.put("/api/v1/auth/local/settings", json={"allowed_networks": ["10.0.0.0/8"]})
        assert r.status_code == 409
        r = await c.put("/api/v1/auth/local/settings", json={"allowed_networks": ["127.0.0.0/8"]})
        assert r.status_code == 200

    async with db.session() as s:
        from mailsafehouse.core import settings_store

        await settings_store.save(s, LocalAuthSettings(allowed_networks=["10.0.0.0/8"]))
    async with api_client(services) as c2:
        r = await c2.post(
            "/api/v1/auth/local/login",
            json={"username": "breakglass", "password": PASSWORD, "code": "123456"},
        )
        assert r.status_code == 401 and "network" in r.json()["detail"]


@pg
async def test_cannot_disable_last_breakglass_admin(db: Database) -> None:
    async with admin_client(db) as (c, _):
        users = (await c.get("/api/v1/users")).json()
        r = await c.post("/api/v1/users/local", json={"username": "second", "password": PASSWORD})
        assert r.status_code == 201
        second = r.json()
        await c.post(
            "/api/v1/auth/local/confirm",
            json={
                "username": "second",
                "password": PASSWORD,
                "code": code_for(second["totp_secret"]),
            },
        )
        me = users[0]["id"]
        assert (
            await c.patch(f"/api/v1/users/{me}", json={"disabled": True})
        ).status_code == 409  # self
        users = {u["username"]: u for u in (await c.get("/api/v1/users")).json()}
        assert (
            await c.patch(f"/api/v1/users/{users['second']['id']}", json={"disabled": True})
        ).status_code == 200

        # The only usable one left cannot be reset either (R12); the disabled
        # one can.
        r = await c.post(f"/api/v1/users/{me}/reset", json={})
        assert r.status_code == 409 and "reset-local-admin" in r.json()["detail"]
        assert (await c.post(f"/api/v1/users/{users['second']['id']}/reset", json={})).is_success

        # Two admins disabling each other at once: one of them stays.
        async with db.session() as s:
            second = await s.get(UserAccount, users["second"]["id"])
            assert second is not None
            second.disabled, second.totp_confirmed = False, True

        async def disable(user_id: int) -> bool:
            try:
                async with db.session() as s:
                    user = await local.keep_a_break_glass_admin(s, user_id)
                    assert user is not None
                    user.disabled = True
                    await asyncio.sleep(0.05)  # the other one waits for this commit
                return True
            except local.LastBreakGlassError:
                return False

        done = await asyncio.gather(disable(me), disable(users["second"]["id"]))
        assert sorted(done) == [False, True]


# --- Entra ------------------------------------------------------------------------

TENANT = "11111111-1111-1111-1111-111111111111"


class FakeMsal:
    """Stands in for msal.ConfidentialClientApplication."""

    claims: dict[str, Any] = {}

    def __init__(self, client_id: str, authority: str, client_credential: Any) -> None:
        assert client_credential == "the-secret"

    def initiate_auth_code_flow(
        self, scopes: list[str], redirect_uri: str, response_mode: str
    ) -> dict[str, Any]:
        assert redirect_uri == "https://backup.test/api/v1/auth/entra/callback"
        return {
            "auth_uri": "https://login.microsoftonline.com/authorize?x=1",
            "state": "st",
            "code_verifier": "v",
        }

    def acquire_token_by_auth_code_flow(
        self, flow: dict[str, Any], params: dict[str, str]
    ) -> dict[str, Any]:
        if params.get("state") != flow["state"]:
            raise ValueError("state mismatch")
        return {"id_token_claims": self.claims}


async def _entra_signin(c: Any, claims: dict[str, Any]) -> Any:
    FakeMsal.claims = claims
    r = await c.get("/api/v1/auth/entra/login")
    assert r.status_code == 303 and r.headers["location"].startswith(
        "https://login.microsoftonline.com/"
    )
    return await c.get("/api/v1/auth/entra/callback", params={"code": "abc", "state": "st"})


@pg
async def test_entra_sign_in_roles(db: Database) -> None:
    async with admin_client(db, msal_app_factory=FakeMsal) as (c, services):
        r = await c.put(
            "/api/v1/auth/entra/config",
            json={
                "enabled": True,
                "tenant_id": TENANT,
                "client_id": "app",
                "credential": "secret",
                "client_secret": "the-secret",
            },
        )
        assert r.status_code == 200 and r.json()["client_secret_set"] is True
        assert "client_secret" not in r.json()

    async with api_client(services) as c:
        assert (await c.get("/api/v1/auth/options")).json()["entra_enabled"] is True
        base = {"tid": TENANT, "oid": "u-1", "preferred_username": "Pat@Contoso.com", "name": "Pat"}

        r = await _entra_signin(c, base | {"roles": ["S365B.Auditor"]})
        assert r.status_code == 303 and r.headers["location"] == "/"
        me = (await c.get("/api/v1/auth/session")).json()
        assert (me["username"], me["role"], me["break_glass"]) == (
            "pat@contoso.com",
            "auditor",
            False,
        )

        # Auditor can look but not change.
        c.headers["X-CSRF-Token"] = me["csrf_token"]
        assert (await c.get("/api/v1/modules")).status_code == 200
        assert (await c.put("/api/v1/modules/fake", json={"enabled": True})).status_code == 403

    async with api_client(services) as c:
        r = await _entra_signin(c, base | {"roles": []})
        assert r.status_code == 303 and "no+Mail+Safehouse+role" in r.headers["location"]
        r = await _entra_signin(c, base | {"tid": "someone-else", "roles": ["S365B.Admin"]})
        assert "different" in r.headers["location"]
        r = await c.get("/api/v1/auth/entra/callback", params={"code": "abc", "state": "st"})
        assert r.status_code == 303 and "expired" in r.headers["location"]  # no flow cookie

    # A name longer than the audit columns once allowed is recorded (R10).
    long = "p" * 200 + "@contoso.com"
    async with api_client(services) as c:
        r = await _entra_signin(c, {"tid": TENANT, "oid": "u-2", "preferred_username": long})
        assert "no+Mail+Safehouse+role" in r.headers["location"]
        r = await _entra_signin(
            c,
            {"tid": TENANT, "oid": "u-2", "preferred_username": long, "roles": ["S365B.Admin"]},
        )
        assert r.headers["location"] == "/"
        assert (await c.get("/api/v1/auth/session")).json()["username"] == long


@pg
async def test_enrolment_confirmation_has_the_sign_in_lockout(db: Database) -> None:
    from mailsafehouse.auth.local import issue_setup_token

    services = make_services(db)
    async with api_client(services) as c:
        async with db.session() as s:
            token = await issue_setup_token(s)
        r = await c.post(
            "/api/v1/auth/bootstrap",
            json={"setup_token": token, "username": "breakglass", "password": PASSWORD},
        )
        secret = r.json()["totp_secret"]
        wrong = {"username": "breakglass", "password": PASSWORD, "code": "000000"}
        for _ in range(5):
            assert (await c.post("/api/v1/auth/local/confirm", json=wrong)).status_code == 400
        right = {**wrong, "code": code_for(secret)}
        r = await c.post("/api/v1/auth/local/confirm", json=right)
        assert r.status_code == 403 and "locked" in r.json()["detail"]

        # And the network allow-list.
        async with db.session() as s:
            await settings_store.save(s, LocalAuthSettings(allowed_networks=["10.0.0.0/8"]))
        r = await c.post("/api/v1/auth/local/confirm", json=right)
        assert r.status_code == 403 and "network" in r.json()["detail"]


@pg
async def test_first_setup_signs_in_with_its_code(db: Database) -> None:
    from mailsafehouse.auth.local import issue_setup_token

    services = make_services(db)
    async with api_client(services) as c:
        async with db.session() as s:
            token = await issue_setup_token(s)
        r = await c.post(
            "/api/v1/auth/bootstrap",
            json={"setup_token": token, "username": "breakglass", "password": PASSWORD},
        )
        code = code_for(r.json()["totp_secret"])
        body = {"username": "breakglass", "password": PASSWORD, "code": code}
        r = await c.post("/api/v1/auth/local/confirm", json={**body, "sign_in": True})
        assert r.status_code == 200, r.text
        assert r.json()["username"] == "breakglass" and r.json()["break_glass"]
        # Signed in: no second code needed (that one could not be used again).
        assert (await c.get("/api/v1/auth/session")).status_code == 200
        r = await c.post("/api/v1/auth/local/login", json=body)
        assert r.status_code == 401 and "already used" in r.json()["detail"]
    async with db.session() as s:
        actions = [(a.action, a.details) for a in (await s.execute(select(AuditLog))).scalars()]
        assert ("auth.login.local", {"recovery_code_used": False, "via": "enrolment"}) in actions


async def test_password_checks_run_off_the_event_loop() -> None:
    import asyncio

    stored = passwords.hash_password(PASSWORD)
    ticks = 0

    async def ticker() -> None:
        nonlocal ticks
        while True:
            await asyncio.sleep(0)
            ticks += 1

    task = asyncio.create_task(ticker())
    assert await passwords.verify_password_async(stored, PASSWORD)
    assert not await passwords.verify_password_async(None, PASSWORD)
    task.cancel()
    assert ticks > 0  # the loop kept running while Argon2 worked
