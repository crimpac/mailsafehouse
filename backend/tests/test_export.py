import io
import zipfile
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
import respx
from icalendar import Calendar

from mailsafehouse.core.catalog import Catalog
from mailsafehouse.core.engine import BackupEngine
from mailsafehouse.core.services import repo_passphrase_context
from mailsafehouse.db.models import RepositoryConfig, Tenant
from mailsafehouse.db.session import Database
from mailsafehouse.graph import GraphClient
from mailsafehouse.graph.auth import StaticToken
from mailsafehouse.jobs.locks import repository_lock
from mailsafehouse.modules.exchange import ExchangeModule
from mailsafehouse.modules.exchange.ics import rrule, to_ics, zone
from mailsafehouse.modules.registry import ModuleRegistry
from mailsafehouse.storage import FilesystemBackend, Repository
from mailsafehouse.storage.crypto import KdfParams
from tests.helpers import admin_client
from tests.test_exchange import ADA, FakeMailbox, ctx

WEEKLY = {
    "pattern": {
        "type": "weekly",
        "interval": 1,
        "daysOfWeek": ["monday", "wednesday"],
        "firstDayOfWeek": "sunday",
    },
    "range": {"type": "endDate", "startDate": "2026-12-07", "endDate": "2027-03-31"},
}


def parse(data: bytes) -> Calendar:
    return Calendar.from_ical(data)


def test_zone_names() -> None:
    assert zone("Pacific Standard Time") == ZoneInfo("America/Los_Angeles")
    assert zone("Europe/Paris") == ZoneInfo("Europe/Paris")
    assert zone("tzone://Microsoft/Custom") == ZoneInfo("UTC")
    assert zone(None) == ZoneInfo("UTC")


def test_recurring_meeting_keeps_its_local_time() -> None:
    event = {
        "id": "e1",
        "iCalUId": "040000008200E00074C5B7101A82E008",
        "subject": "Standup; daily, short",
        # 09:00 in Los Angeles (winter), stored by Graph in UTC.
        "start": {"dateTime": "2026-12-07T17:00:00.0000000", "timeZone": "UTC"},
        "end": {"dateTime": "2026-12-07T17:15:00.0000000", "timeZone": "UTC"},
        "originalStartTimeZone": "Pacific Standard Time",
        "originalEndTimeZone": "Pacific Standard Time",
        "type": "seriesMaster",
        "recurrence": WEEKLY,
        "body": {"contentType": "html", "content": "<p>Agenda <b>here</b></p>"},
        "location": {"displayName": "Room 1"},
        "organizer": {"emailAddress": {"name": "Ada", "address": "ada@x.test"}},
        "attendees": [
            {
                "type": "required",
                "status": {"response": "accepted"},
                "emailAddress": {"name": "Bob", "address": "bob@x.test"},
            },
            {
                "type": "optional",
                "status": {"response": "none"},
                "emailAddress": {"address": "cy@x.test"},
            },
        ],
        "isReminderOn": True,
        "reminderMinutesBeforeStart": 15,
        "showAs": "busy",
        "sensitivity": "private",
        "categories": ["Blue"],
        "lastModifiedDateTime": "2026-12-01T10:00:00Z",
    }
    cal = parse(to_ics([("event", event), ("message", {})], "Calendar"))
    assert cal["x-wr-calname"] == "Calendar"
    [vevent] = cal.walk("VEVENT")
    start = vevent.decoded("dtstart")
    assert start == datetime(2026, 12, 7, 9, 0, tzinfo=ZoneInfo("America/Los_Angeles"))
    assert str(vevent["dtstart"].params["tzid"]) == "America/Los_Angeles"
    assert [tz["tzid"] for tz in cal.walk("VTIMEZONE")] == ["America/Los_Angeles"]
    rule = vevent["rrule"]
    assert rule["freq"] == ["WEEKLY"] and rule["byday"] == ["MO", "WE"]
    # The last day, at the meeting's time, in UTC (09:00 PDT = 16:00 UTC).
    assert rule["until"] == [datetime(2027, 3, 31, 16, 0, tzinfo=UTC)]
    assert vevent["uid"] == "040000008200E00074C5B7101A82E008"
    assert vevent["summary"] == "Standup; daily, short"
    assert "Agenda here" in vevent["description"]
    assert vevent["location"] == "Room 1"
    assert str(vevent["organizer"]) == "mailto:ada@x.test"
    attendees = {str(a): a.params for a in vevent["attendee"]}
    assert attendees["mailto:bob@x.test"]["partstat"] == "ACCEPTED"
    assert attendees["mailto:cy@x.test"]["role"] == "OPT-PARTICIPANT"
    assert vevent["class"] == "PRIVATE" and vevent["transp"] == "OPAQUE"
    [alarm] = vevent.walk("VALARM")
    assert alarm.decoded("trigger").total_seconds() == -15 * 60


def test_all_day_event_and_other_rules() -> None:
    event = {
        "id": "e2",
        "subject": "New Year",
        "isAllDay": True,
        "start": {"dateTime": "2027-01-01T00:00:00.0000000", "timeZone": "UTC"},
        "end": {"dateTime": "2027-01-02T00:00:00.0000000", "timeZone": "UTC"},
        "originalStartTimeZone": "Pacific Standard Time",
        "isCancelled": True,
        "showAs": "free",
        "recurrence": {
            "pattern": {"type": "absoluteYearly", "interval": 1, "month": 1, "dayOfMonth": 1},
            "range": {"type": "numbered", "numberOfOccurrences": 5},
        },
    }
    [vevent] = parse(to_ics([("event", event)])).walk("VEVENT")
    assert vevent.decoded("dtstart") == date(2027, 1, 1)
    assert vevent.decoded("dtend") == date(2027, 1, 2)
    assert vevent["status"] == "CANCELLED" and vevent["transp"] == "TRANSPARENT"
    assert vevent["rrule"]["count"] == [5] and vevent["rrule"]["bymonth"] == [1]

    monthly = rrule(
        {
            "pattern": {
                "type": "relativeMonthly",
                "interval": 2,
                "daysOfWeek": ["friday"],
                "index": "last",
            },
            "range": {"type": "endDate", "endDate": "2027-06-30"},
        },
        date(2027, 1, 29),
    )
    assert monthly == {
        "interval": 2,
        "freq": "MONTHLY",
        "byday": ["FR"],
        "bysetpos": -1,
        "until": date(2027, 6, 30),
    }
    assert rrule({"pattern": {"type": "unknownFutureValue"}}, date(2027, 1, 1)) is None


def test_task() -> None:
    task = {
        "id": "t1",
        "title": "File taxes",
        "status": "completed",
        "importance": "high",
        "dueDateTime": {"dateTime": "2027-04-15T00:00:00.0000000", "timeZone": "UTC"},
        "completedDateTime": {"dateTime": "2027-04-10T00:00:00.0000000", "timeZone": "UTC"},
        "body": {"contentType": "text", "content": "Use last year's forms"},
        "checklistItems": [
            {"displayName": "W-2", "isChecked": True},
            {"displayName": "1099", "isChecked": False},
        ],
        "isReminderOn": True,
        "reminderDateTime": {"dateTime": "2027-04-14T16:00:00.0000000", "timeZone": "UTC"},
        "createdDateTime": "2027-01-02T08:00:00Z",
    }
    [todo] = parse(to_ics([("task", task)])).walk("VTODO")
    assert todo["summary"] == "File taxes"
    assert todo["status"] == "COMPLETED" and todo["priority"] == 1
    assert todo.decoded("due") == date(2027, 4, 15)
    assert todo.decoded("completed") == datetime(2027, 4, 10, tzinfo=UTC)
    assert todo["description"] == "Use last year's forms\n\n[x] W-2\n[ ] 1099"
    [alarm] = todo.walk("VALARM")
    assert alarm.decoded("trigger") == datetime(2027, 4, 14, 16, 0, tzinfo=UTC)


@pytest.mark.postgres
@respx.mock
async def test_export_endpoint(db: Database, tmp_path: Path) -> None:
    box = FakeMailbox()
    box.install(respx.mock)
    registry = ModuleRegistry.from_classes([ExchangeModule])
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
            rows = await Catalog(s).sync_objects(t.id, "exchange", [ADA], datetime.now(UTC))
        engine = BackupEngine(db, repo, r.id)
        async with GraphClient(StaticToken("t")) as g:
            c_ = ctx(g, include_calendar=True, include_tasks=True, include_contacts=True)
            res = await engine.backup_object(ExchangeModule(), c_, rows[0])
            assert res.error is None, res.error
        obj = rows[0].id

        async def export(**body: object) -> tuple[int, bytes, dict[str, str]]:
            resp = await c.post(
                "/api/v1/browse/export", json={"object_id": obj, "format": "ics"} | body
            )
            return resp.status_code, resp.content, dict(resp.headers)

        status, data, headers = await export(path="Calendar")
        assert status == 200, data
        assert headers["content-type"].startswith("text/calendar")
        assert 'filename="Calendar.ics"' in headers["content-disposition"]
        cal = parse(data)
        assert sorted(str(e["summary"]) for e in cal.walk("VEVENT")) == ["Review", "Standup"]
        assert cal["x-wr-calname"] == "Calendar"

        status, data, _ = await export(path="Tasks")
        assert sorted(str(x["summary"]) for x in parse(data).walk("VTODO")) == [
            "Call Mum",
            "File taxes",
        ]

        # One picked item; the file is named after it.
        items = (
            await c.get(f"/api/v1/browse/objects/{obj}/items", params={"path": "Holidays"})
        ).json()["items"]
        status, data, headers = await export(item_ids=[items[0]["item_id"]])
        assert status == 200 and "New%20Year.ics" in headers["content-disposition"]
        assert [str(e["summary"]) for e in parse(data).walk("VEVENT")] == ["New Year"]

        # Newest first by each item's own date: received, start or due.
        listed = (
            await c.get(
                f"/api/v1/browse/objects/{obj}/items", params={"sort": "-date", "limit": 1000}
            )
        ).json()["items"]
        dated = [
            next(i["metadata"][k] for k in ("received", "start", "due") if i["metadata"].get(k))
            for i in listed
            if i["item_type"] != "contact"
        ]
        assert len(dated) > 3 and dated == sorted(dated, reverse=True)
        assert {i["item_type"] for i in listed} >= {"message", "event", "task"}

        # Contacts download as vCards, a folder at a time.
        [bob] = [i for i in listed if i["name"] == "Bob Jones"]
        status, data, headers = await export(format="vcf", path=bob["path"])
        assert status == 200, data
        assert headers["content-type"].startswith("text/vcard")
        assert f'filename="{bob["path"]}.vcf"' in headers["content-disposition"]
        text = data.decode()
        assert text.count("BEGIN:VCARD") == 3  # with its subfolders
        assert "FN:Bob Jones\r\n" in text
        assert "EMAIL;TYPE=INTERNET:c1@x.test" in text
        # No contacts in a calendar.
        assert (await export(format="vcf", path="Calendar"))[0] == 404

        # Messages download as a ZIP of .eml files, in their folders.
        status, data, headers = await export(format="eml", path="Inbox")
        assert status == 200, data
        assert headers["content-type"] == "application/zip"
        assert 'filename="Inbox.zip"' in headers["content-disposition"]
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = archive.namelist()
            assert names and all(n.startswith("Inbox/") and n.endswith(".eml") for n in names)
            assert len(set(names)) == len(names)
            first = archive.read(names[0])
            assert b"Subject:" in first or b"subject:" in first.lower()
        # The repository is free again once the download is sent.
        async with repository_lock(db, r.id, exclusive=True, wait=False):
            pass

        # Mail does not export to .ics.
        assert (await export(path="Inbox"))[0] == 404
        assert (
            await c.post("/api/v1/browse/export", json={"object_id": obj, "format": "pst"})
        ).status_code == 422
        assert (
            await c.post("/api/v1/browse/export", json={"object_id": 999999, "format": "ics"})
        ).status_code == 404


def test_vcard() -> None:
    from mailsafehouse.modules.exchange.vcf import to_vcf

    contact = {
        "id": "c1",
        "displayName": "Dr. Ana María López, PhD",
        "givenName": "Ana María",
        "surname": "López",
        "title": "Dr.",
        "companyName": "Contoso; Ltd",
        "jobTitle": "Head of research",
        "emailAddresses": [{"name": "Ana", "address": "ana@contoso.test"}, {"address": ""}],
        "mobilePhone": "+34 600 000 000",
        "businessPhones": ["+34 910 000 000"],
        "homePhones": [],
        "businessAddress": {"street": "Calle Mayor 1\nPiso 2", "city": "Madrid"},
        "homeAddress": {},
        "birthday": "1980-02-29T11:59:00Z",
        "personalNotes": "Met at the conference, " + "very " * 20 + "helpful.",
        "categories": ["Work", "VIP"],
    }
    data = to_vcf([contact, {"id": "c2", "emailAddresses": [{"address": "x@y.test"}]}])
    assert data.count(b"BEGIN:VCARD") == 2 and data.endswith(b"END:VCARD\r\n")
    lines = data.decode().split("\r\n")
    assert all(len(line.encode()) <= 75 for line in lines)
    text = data.decode().replace("\r\n ", "")  # unfolded
    assert "FN:Dr. Ana María López\\, PhD\r\n" in text
    assert "N:López;Ana María;;Dr.;\r\n" in text
    assert "ORG:Contoso\\; Ltd;\r\n" in text
    assert "EMAIL;TYPE=INTERNET:ana@contoso.test\r\n" in text and text.count("EMAIL") == 2
    assert "TEL;TYPE=CELL:+34 600 000 000" in text and "TEL;TYPE=WORK,VOICE:" in text
    assert "ADR;TYPE=WORK:;;Calle Mayor 1\\nPiso 2;Madrid;;;\r\n" in text
    assert "ADR;TYPE=HOME" not in text
    assert "BDAY:1980-02-29\r\n" in text and "CATEGORIES:Work,VIP\r\n" in text
    assert "FN:x@y.test\r\n" in text  # no name: the email address


async def test_zip_stream_of_large_and_small_files() -> None:
    import os

    from mailsafehouse.core.zipstream import zip_stream
    from mailsafehouse.modules.sdk import ExportFile

    big = os.urandom(3 << 20)  # incompressible: several pieces

    async def pieces() -> AsyncIterator[bytes]:
        for start in range(0, len(big), 64 << 10):
            yield big[start : start + (64 << 10)]

    files = [ExportFile("a/big.bin", pieces()), ExportFile("small.txt", b"hello")]
    out = [p async for p in zip_stream(files, datetime(2026, 12, 5, tzinfo=UTC))]
    assert len(out) > 2  # sent as it was written
    with zipfile.ZipFile(io.BytesIO(b"".join(out))) as archive:
        assert archive.namelist() == ["a/big.bin", "small.txt"]
        assert archive.read("a/big.bin") == big and archive.read("small.txt") == b"hello"
        assert archive.testzip() is None
