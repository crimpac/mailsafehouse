"""Test helpers: services with fakes, and signed-in API clients."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pyotp

from mailsafehouse.api.app import create_app
from mailsafehouse.auth.local import issue_setup_token
from mailsafehouse.core.config import Settings
from mailsafehouse.core.secrets import SecretBox
from mailsafehouse.core.services import Services
from mailsafehouse.db.session import Database
from mailsafehouse.graph.auth import StaticToken
from mailsafehouse.graph.client import GraphClient
from mailsafehouse.modules.registry import ModuleRegistry
from tests.conftest import TEST_DB
from tests.fake_module import FakeModule, OtherModule

PASSWORD = "a-long-enough-passphrase"


def make_services(db: Database, **kw: Any) -> Services:
    settings = Settings(
        database_url=TEST_DB or "postgresql+psycopg://unused@localhost/unused",  # type: ignore[arg-type]
        base_url="https://backup.test",
    )
    return Services(
        settings=settings,
        db=db,
        registry=kw.pop("registry", None) or ModuleRegistry.from_classes([FakeModule, OtherModule]),
        secrets=SecretBox(b"k" * 32),
        graph_factory=lambda tenant, app: GraphClient(StaticToken("x")),
        **kw,
    )


@asynccontextmanager
async def api_client(services: Services) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(services)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="https://backup.test") as c:
        yield c


def code_for(secret: str, offset_steps: int = 0) -> str:
    """TOTP code for the current step plus ``offset_steps``.

    Waits out the last second of a 30-second step, so the server checks the
    code in the same step it was made for (otherwise an offset code can fall
    outside the accepted window and the test fails at random).
    """
    import time

    left = 30 - time.time() % 30
    if left < 1.0:
        time.sleep(left + 0.05)
    return pyotp.TOTP(secret).at(time.time() + offset_steps * 30)


async def bootstrap_admin(
    services: Services, client: httpx.AsyncClient, username: str = "breakglass"
) -> dict[str, Any]:
    async with services.db.session() as s:
        token = await issue_setup_token(s)
    r = await client.post(
        "/api/v1/auth/bootstrap",
        json={"setup_token": token, "username": username, "password": PASSWORD},
    )
    assert r.status_code == 200, r.text
    enrol: dict[str, Any] = r.json()
    r = await client.post(
        "/api/v1/auth/local/confirm",
        json={
            "username": username,
            "password": PASSWORD,
            "code": code_for(enrol["totp_secret"], -1),
        },
    )
    assert r.status_code == 200 and r.json() is None, r.text
    return enrol


async def login_local(client: httpx.AsyncClient, username: str, secret: str) -> str:
    r = await client.post(
        "/api/v1/auth/local/login",
        json={"username": username, "password": PASSWORD, "code": code_for(secret)},
    )
    assert r.status_code == 200, r.text
    csrf: str = r.json()["csrf_token"]
    client.headers["X-CSRF-Token"] = csrf
    return csrf


@asynccontextmanager
async def admin_client(
    db: Database, **kw: Any
) -> AsyncIterator[tuple[httpx.AsyncClient, Services]]:
    services = make_services(db, **kw)
    async with api_client(services) as c:
        enrol = await bootstrap_admin(services, c)
        await login_local(c, "breakglass", enrol["totp_secret"])
        yield c, services
