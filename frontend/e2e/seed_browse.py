"""Seed two Entra and Exchange backup runs (fake tenant) into the dev database for the smoke test.

Run from backend/ with the dev environment: ``python ../frontend/e2e/seed_browse.py``.
Needs a repository (the smoke test creates one first).
"""

import asyncio
from datetime import UTC, datetime
from email.message import EmailMessage

import httpx

import respx
import structlog
from sqlalchemy import select

from mailsafehouse.core.catalog import Catalog
from mailsafehouse.core.config import get_settings
from mailsafehouse.core.engine import BackupEngine
from mailsafehouse.core.services import Services
from mailsafehouse.db.models import BackupJob, JobRun, RepositoryConfig, RunKind, RunStatus, Tenant
from mailsafehouse.graph import GraphClient
from mailsafehouse.graph.auth import StaticToken
from mailsafehouse.modules.entra import EntraModule
from mailsafehouse.modules.exchange import ExchangeConfig, ExchangeModule
from mailsafehouse.modules.sdk import EmptyConfig, ModuleContext, ProtectedObject
from tests.test_entra import FakeTenant
from tests.test_exchange import FakeMailbox


class Mailbox(FakeMailbox):
    """The test mailbox, with one realistic HTML message with an attachment."""

    def _mime(self, r: httpx.Request) -> httpx.Response:
        mid = r.url.path.split("/")[-2]
        if mid != "m1":
            return super()._mime(r)
        msg = EmailMessage()
        msg["Subject"] = "Hello"
        msg["From"] = "Bob Example <bob@contoso.test>"
        msg["To"] = "Ada Lovelace <ada@contoso.test>"
        msg["Date"] = "Mon, 30 Nov 2026 09:00:00 +0000"
        msg.set_content(
            "<html><body><p>Hi Ada,</p><p>The <b>Q4 numbers</b> are attached.</p>"
            "<p>Bob</p><img src='https://tracker.example/x.gif'></body></html>",
            subtype="html",
        )
        msg.add_attachment(b"a,b\n1,2\n", maintype="text", subtype="csv", filename="q4.csv")
        return httpx.Response(200, content=msg.as_bytes())


async def main() -> None:
    sv = Services.from_settings(get_settings())
    module = EntraModule()
    fake = FakeTenant()
    fake.users += [
        {"id": f"u{n}", "displayName": name, "userPrincipalName": f"{name.lower()}@contoso.test",
         "accountEnabled": True, "userType": "Member", "jobTitle": "Staff"}
        for n, name in enumerate(["Carmen", "Dmitri", "Eun-ji", "Farah"], start=3)
    ]
    for u in fake.users:  # primary email address, shown in the browse grid
        u.setdefault("mail", f"{u['displayName'].lower()}@contoso.test")
    router = respx.mock(assert_all_called=False, assert_all_mocked=False)
    mailbox = Mailbox()
    mailbox.install(router)  # first: the tenant's /users route below replaces the mailbox's
    fake.install(router)
    router.route(host="graph.microsoft.com").respond(json={"value": []})
    async with sv.db.session() as s:
        repo_row = (await s.execute(select(RepositoryConfig))).scalars().first()
        tenant = Tenant(tenant_id="11111111-2222-3333-4444-555555555555", display_name="Contoso")
        s.add(tenant)
        await s.flush()
        ctx_objs = [o async for o in module.discover(None)]  # type: ignore[arg-type]
        rows = await Catalog(s).sync_objects(tenant.id, "entra", ctx_objs, datetime.now(UTC))
        mail_rows = await Catalog(s).sync_objects(
            tenant.id,
            "exchange",
            [ProtectedObject("mailbox", "u1", "Ada Lovelace", {"mail": "ada@contoso.test", "type": "user"})],
            datetime.now(UTC),
        )
    repo = await sv.open_repository(repo_row)
    engine = BackupEngine(sv.db, repo, repo_row.id)
    with router:
        graph = GraphClient(StaticToken("t"))
        ctx = ModuleContext(tenant.tenant_id, EmptyConfig(), graph, structlog.get_logger())
        mail_ctx = ModuleContext(tenant.tenant_id, ExchangeConfig(), graph, structlog.get_logger())
        for n in range(2):
            if n == 1:
                fake.users[1]["accountEnabled"] = False
                fake.users[1]["jobTitle"] = "Left the company"
                fake.users.pop(2)
                fake.members["g1"].append({"@odata.type": "#microsoft.graph.user", "id": "u4"})
                mailbox.messages["m2"]["folder"] = "projects"
                del mailbox.messages["m3"]
            async with sv.db.session() as s:
                run = JobRun(kind=RunKind.BACKUP, status=RunStatus.RUNNING, requested_by="seed",
                             started_at=datetime.now(UTC))
                s.add(run)
                await s.flush()
                run_id = run.id
            for row in rows:
                await engine.backup_object(module, ctx, row, run_fk=run_id)
            res = await engine.backup_object(ExchangeModule(), mail_ctx, mail_rows[0], run_fk=run_id)
            assert res.error is None, res.error
            async with sv.db.session() as s:
                r = await s.get(JobRun, run_id)
                r.status, r.finished_at = RunStatus.SUCCESS, datetime.now(UTC)
            await asyncio.sleep(1.1)
        await graph.aclose()
    # A run in progress, as the worker reports it, for the Jobs page.
    async with sv.db.session() as s:
        job = (await s.execute(select(BackupJob))).scalars().first()
        now = datetime.now(UTC)
        s.add(
            JobRun(
                job_fk=job.id if job else None,
                kind=RunKind.BACKUP,
                status=RunStatus.RUNNING,
                requested_by="breakglass",
                started_at=now,
                progress={
                    "phase": "backing_up", "modules_total": 2, "modules_done": 1,
                    "module": "exchange", "module_name": "Exchange Online",
                    "noun": ["mailbox", "mailboxes"], "objects_total": 10, "objects_done": 3,
                    "objects_failed": 0, "items_expected": 48210, "items_done": 17944,
                    "percent": 37.2, "eta_seconds": 1520, "items_per_minute": 1130,
                    "stored": {"new": 17944, "bytes": 2_431_000_000},
                    "active": [
                        {"object": "Ada Lovelace", "message": "Inbox/Projects", "done": 2210, "total": 9120, "unit": "items"},
                        {"object": "Help desk", "message": "Sent Items", "done": 830, "total": 4400, "unit": "items"},
                    ],
                    "updated_at": now.isoformat(),
                },
            )
        )
    await sv.db.dispose()
    print("seeded")


asyncio.run(main())
