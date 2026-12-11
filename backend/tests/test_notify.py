from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import select

from mailsafehouse.api.routes_notifications import exchange_script
from mailsafehouse.core import settings_store
from mailsafehouse.core.branding import Branding
from mailsafehouse.core.events import emit
from mailsafehouse.db.models import Event, JobRun
from mailsafehouse.db.session import Database
from mailsafehouse.jobs.runner import JobRunner
from mailsafehouse.modules.sdk import EventType, ItemVersion, Severity
from mailsafehouse.notify.delivery import RETRY_DELAYS, deliver_pending
from mailsafehouse.notify.message import Message, render
from mailsafehouse.notify.senders import SendError, SmtpNotifier
from mailsafehouse.notify.settings import NotificationSettings
from tests.fake_module import FakeModule
from tests.helpers import admin_client, make_services


class Outbox:
    """Fake notifiers: records sends; methods listed in ``broken`` fail."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, Message, list[str]]] = []
        self.broken: set[str] = set()

    def __call__(self, method: str) -> "Outbox._N":
        return Outbox._N(self, method)

    class _N:
        def __init__(self, box: "Outbox", method: str) -> None:
            self.box, self.name = box, method

        async def send(self, message: Message, recipients: list[str]) -> None:
            if self.name in self.box.broken:
                raise SendError(f"{self.name} is down")
            self.box.sent.append((self.name, message, recipients))


def test_render_escapes_and_brands() -> None:
    ev = Event(
        type="job_failed",
        severity="error",
        subject="Backup failed: <nightly>",
        body={"job": "nightly", "failures": [{"object": "Users", "error": "403 & denied"}]},
    )
    msg = render(
        ev, Branding(product_name="Contoso Backup", email_footer="IT desk"), "https://b.test"
    )
    assert msg.subject == "[Contoso Backup] [ERROR] Backup failed: <nightly>"
    assert "&lt;nightly&gt;" in msg.html and "403 &amp; denied" in msg.html
    assert "Users: 403 & denied" in msg.text and "https://b.test/jobs" in msg.text
    assert "IT desk" in msg.text
    assert render(ev, Branding(), "https://b.test", "[X]").subject.startswith("[X] [ERROR]")


def test_exchange_script_is_filled_in() -> None:
    script = exchange_script("backup-alerts@contoso.test", "app-1", "sp-1")
    assert "$sender = 'backup-alerts@contoso.test'" in script
    assert "-Alias 'backup-alerts'" in script and "-ObjectId 'sp-1'" in script
    assert "Application Mail.Send" in script and "Test-ServicePrincipalAuthorization" in script
    assert "Set-ManagementScope" in script and "PrimarySmtpAddress.ToString()" in script
    assert "Get-ManagementRoleAssignment" in script and "already exists" not in script


async def test_smtp_requires_configuration() -> None:
    with pytest.raises(SendError, match="not configured"):
        await SmtpNotifier("", 25, "none", "").send(Message("s", "t", "h"), ["a@b.test"])


async def test_smtp_errors_are_readable() -> None:
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    # Closed again: nothing listens there, so the connection is refused.
    with pytest.raises(SendError, match="connection refused"):
        await SmtpNotifier("127.0.0.1", port, "none", "a@b.test", timeout=5).send(
            Message("s", "t", "h"), ["a@b.test"]
        )


@pytest.mark.postgres
async def test_delivery_outcomes(db: Database) -> None:
    box = Outbox()
    services = make_services(db, notifier_factory=box)
    now = datetime.now(UTC)

    async def add(severity: Severity, dedup: str | None = None) -> int:
        async with db.session() as s:
            return (await emit(s, "job_failed", severity, "x", dedup_key=dedup)).id

    async def status(event_id: int) -> Event:
        async with db.session() as s:
            ev = await s.get(Event, event_id)
            assert ev is not None
            return ev

    # Email off: recorded, not sent.
    off = await add(Severity.ERROR)
    assert await deliver_pending(services, now=now) == {"skipped": 1}
    assert (await status(off)).delivery_status == "skipped"

    async with db.session() as s:
        await settings_store.save(
            s,
            NotificationSettings(
                enabled=True, recipients=["admin@x.test"], method="graph", fallback="smtp"
            ),
        )
    info, first, again = (
        await add(Severity.INFO),
        await add(Severity.ERROR, "k"),
        await add(Severity.ERROR, "k"),
    )
    counts = await deliver_pending(services, now=now)
    assert counts == {"skipped": 1, "sent": 1, "throttled": 1}
    assert [(await status(i)).delivery_status for i in (info, first, again)] == [
        "skipped",
        "sent",
        "throttled",
    ]
    assert box.sent[0][0] == "graph" and box.sent[0][2] == ["admin@x.test"]

    # Asked for (a restore's "Notify when it finishes"): sent below the minimum severity.
    async with db.session() as s:
        asked = (await emit(s, "restore_succeeded", Severity.INFO, "x", body={"always": True})).id
    assert await deliver_pending(services, now=now) == {"sent": 1}
    assert (await status(asked)).delivery_status == "sent"

    # Primary down: the fallback sends and the note says so.
    box.broken = {"graph"}
    fb = await add(Severity.WARNING)
    await deliver_pending(services, now=now)
    ev = await status(fb)
    assert ev.delivery_status == "sent" and "sent by smtp" in (ev.delivery_error or "")

    # Everything down: retried with back-off, then failed.
    box.broken = {"graph", "smtp"}
    down = await add(Severity.ERROR)
    t = now
    for delay in RETRY_DELAYS:
        assert await deliver_pending(services, now=t) == {"retry": 1}
        assert await deliver_pending(services, now=t) == {}  # not due yet
        t += delay
    assert await deliver_pending(services, now=t) == {"failed": 1}
    ev = await status(down)
    assert ev.delivery_attempts == len(RETRY_DELAYS) + 1 and "graph is down" in (
        ev.delivery_error or ""
    )


@pytest.mark.postgres
async def test_settings_api_and_test_send(db: Database) -> None:
    box = Outbox()
    async with admin_client(db, notifier_factory=box) as (c, _):
        got = (await c.get("/api/v1/settings/notifications")).json()
        assert got["enabled"] is False and got["has_smtp_password"] is False
        assert got["notifications_app"] is None and got["exchange_script"] == ""

        bad = await c.put("/api/v1/settings/notifications", json={"recipients": ["not-an-address"]})
        assert bad.status_code == 422
        nobody = await c.put("/api/v1/settings/notifications", json={"enabled": True})
        assert nobody.status_code == 422 and "at least one recipient" in nobody.text

        body = {
            "enabled": True,
            "recipients": ["a@x.test", " a@x.test ", "b@x.test"],
            "method": "smtp",
            "smtp_host": "relay.x.test",
            "smtp_from": "backup@x.test",
            "smtp_password": "s3cret",
        }
        saved = (await c.put("/api/v1/settings/notifications", json=body)).json()
        assert saved["recipients"] == ["a@x.test", "b@x.test"] and saved["has_smtp_password"]
        assert "s3cret" not in str(saved)
        # Omitting the password keeps it.
        saved = (
            await c.put("/api/v1/settings/notifications", json=body | {"smtp_password": None})
        ).json()
        assert saved["has_smtp_password"] is True

        assert (
            await c.post("/api/v1/settings/notifications/test", json={"method": "smtp"})
        ).status_code == 200
        assert box.sent[-1][1].subject.endswith("Test email")
        box.broken = {"smtp"}
        r = await c.post("/api/v1/settings/notifications/test", json={"method": "smtp"})
        assert r.status_code == 502 and "smtp is down" in r.text

        async with db.session() as s:
            await emit(s, "job_failed", Severity.ERROR, "Backup failed: nightly")
        events = (await c.get("/api/v1/events")).json()
        assert (
            events[0]["subject"] == "Backup failed: nightly"
            and events[0]["delivery_status"] == "pending"
        )
        assert events[0]["type"] == "job_failed"


class AlertingModule(FakeModule):
    id = "fake"

    def event_types(self) -> list[EventType]:
        return [EventType("box_changed", "Box contents changed", Severity.WARNING)]

    def change_event(self, item_type: str, change: str, version: ItemVersion) -> str | None:
        return "box_changed"


@pytest.mark.postgres
async def test_changes_after_first_backup_raise_one_alert(db: Database, tmp_path: Path) -> None:
    from mailsafehouse.modules.registry import ModuleRegistry
    from tests.test_api_jobs import seed_job

    services = make_services(db)
    services.registry = ModuleRegistry.from_classes([AlertingModule])
    job_id = await seed_job(db, tmp_path, services, modules=["fake"])
    runner = JobRunner(services)
    await runner.run_backup_job(job_id)  # first backup: everything is new, no alert
    async with db.session() as s:
        assert [e.type for e in (await s.execute(select(Event))).scalars()] == ["job_succeeded"]
    run2 = await runner.run_backup_job(job_id)
    async with db.session() as s:
        alerts = (
            (await s.execute(select(Event).where(Event.type == "fake.box_changed"))).scalars().all()
        )
        assert len(alerts) == 1
        a = alerts[0]
        assert a.severity == "warning" and a.run_fk == run2 and a.subject.endswith("(3 items)")
        assert {i["change"] for i in a.body["items"]} == {"new"}
        assert await s.get(JobRun, run2) is not None


def test_entra_alert_rules() -> None:
    from mailsafehouse.modules.entra import EntraModule

    m = EntraModule()
    ids = {e.id for e in m.event_types()}
    v = ItemVersion(item_key="k", item_type="ca_policy", name="MFA")
    assert m.change_event("ca_policy", "changed", v) == "conditional_access_changed" in ids
    assert m.change_event("role_assignment", "new", v) == "privileged_roles_changed"
    assert m.change_event("user", "changed", v) is None
    assert {m.change_event(t, "new", v) for t in ("policy", "oauth2_grant", "application")} <= ids
