from collections.abc import AsyncIterator
from datetime import datetime
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select

from mailsafehouse.core.services import Services, repo_passphrase_context
from mailsafehouse.db.models import (
    AppPurpose,
    AppRegistration,
    BackupJob,
    Event,
    JobRun,
    ModuleState,
    RepositoryConfig,
    RunStatus,
    Tenant,
)
from mailsafehouse.db.session import Database
from mailsafehouse.jobs.runner import JobRunner, is_due, selected
from mailsafehouse.storage import FilesystemBackend, Repository
from mailsafehouse.storage.crypto import KdfParams
from tests.helpers import admin_client, api_client, make_services


@pytest.fixture
async def client(db: Database) -> AsyncIterator[httpx.AsyncClient]:
    async with admin_client(db) as (c, _):
        yield c


@pytest.mark.postgres
async def test_health_and_system(client: httpx.AsyncClient) -> None:
    assert (await client.get("/healthz")).json() == {"status": "ok", "database": True}
    info = (await client.get("/api/v1/system")).json()
    assert info["modules_installed"] == ["fake", "other"]
    assert info["module_names"] == ["Fake workload", "Other workload"]
    assert info["setup_complete"] is False


@pytest.mark.postgres
async def test_enable_module_changes_permissions(client: httpx.AsyncClient, db: Database) -> None:
    mods = (await client.get("/api/v1/modules")).json()
    assert [m["enabled"] for m in mods] == [False, False]
    assert (await client.get("/api/v1/permissions")).json() == {"backup": {}, "restore": {}}

    r = await client.put(
        "/api/v1/modules/fake", json={"enabled": True, "config": {"include_archive": True}}
    )
    assert r.status_code == 200 and r.json()["enabled"] is True
    perms = (await client.get("/api/v1/permissions")).json()
    assert perms["backup"] == {"Mail.Read": ["fake"], "User.Read.All": ["fake"]}
    assert "Files.ReadWrite.All" in perms["restore"]

    bad = await client.put("/api/v1/modules/fake", json={"config": {"include_archive": "maybe"}})
    assert bad.status_code == 422
    assert (await client.put("/api/v1/modules/nope", json={"enabled": True})).status_code == 404


@pytest.mark.postgres
async def test_admin_endpoints_refused_when_signed_out(db: Database) -> None:
    async with api_client(make_services(db)) as c:
        assert (await c.get("/api/v1/modules")).status_code == 401
        assert (await c.get("/healthz")).status_code == 200


async def seed_job(
    db: Database,
    tmp_path: Path,
    services: Services,
    *,
    modules: list[str],
    granted: tuple[str, ...] = ("Mail.Read", "User.Read.All"),
) -> int:
    repo = await Repository.init(
        FilesystemBackend(tmp_path),
        "pw",
        kdf=KdfParams.new(time_cost=1, memory_kib=8, parallelism=1),
    )
    async with db.session() as s:
        tenant = Tenant(tenant_id="00000000-0000-0000-0000-000000000001")
        s.add(tenant)
        await s.flush()
        s.add(
            AppRegistration(
                tenant_fk=tenant.id,
                purpose=AppPurpose.BACKUP,
                client_id="c",
                object_id="o",
                cert_thumbprint="t",
                cert_not_after=datetime(2030, 1, 1),
                certificate_pem="",
                private_key_enc="",
                granted_permissions=list(granted),
            )
        )
        repo_row = RepositoryConfig(
            name="local", location=str(tmp_path), repo_id=repo.repo_id, passphrase_enc=""
        )
        s.add(repo_row)
        await s.flush()
        repo_row.passphrase_enc = services.secrets.encrypt(b"pw", repo_passphrase_context(repo_row))
        s.add(ModuleState(module_id="fake", enabled=True, config={}))
        job = BackupJob(
            name="nightly",
            schedule="0 22 * * *",
            repository_fk=repo_row.id,
            modules=modules,
            selection={"fake": {"exclude": ["id-1"]}},
        )
        s.add(job)
        await s.flush()
        return job.id


@pytest.mark.postgres
async def test_run_backup_job_end_to_end(db: Database, tmp_path: Path) -> None:
    services = make_services(db)
    job_id = await seed_job(db, tmp_path, services, modules=["fake"])
    run_id = await JobRunner(services).run_backup_job(job_id)
    async with db.session() as s:
        run = await s.get(JobRun, run_id)
        assert run is not None and run.status is RunStatus.SUCCESS, run.error if run else None
        assert run.stats["totals"]["new"] == 3  # one object (id-1 excluded), 3 items
        events = (await s.execute(select(Event))).scalars().all()
        assert [e.type for e in events] == ["job_succeeded"]

    # Second run resumes from saved state and adds the next 3 items.
    run2 = await JobRunner(services).run_backup_job(job_id)
    async with db.session() as s:
        r2 = await s.get(JobRun, run2)
        assert r2 is not None and r2.stats["totals"]["new"] == 3
        # Kept with the run for good, for whoever asks later what was backed up.
        (obj,) = r2.stats["objects"]
        assert obj["object_id"] == "id-0" and obj["outcome"] == "complete"
        assert obj["mode"] == "incremental" and obj["held_items"] == 6
        assert obj["started_at"] <= obj["finished_at"]
        ctx = r2.stats["context"]
        assert ctx["repository"]["name"] == "local" and ctx["modules"] == ["fake"]
        assert ctx["tenant_id"] and ctx["version"]


@pytest.mark.postgres
async def test_job_with_disabled_module_fails_and_alerts(db: Database, tmp_path: Path) -> None:
    services = make_services(db)
    job_id = await seed_job(db, tmp_path, services, modules=["other"])  # "other" not enabled
    run_id = await JobRunner(services).run_backup_job(job_id)
    async with db.session() as s:
        run = await s.get(JobRun, run_id)
        assert run is not None and run.status is RunStatus.FAILED
        ev = (await s.execute(select(Event))).scalars().one()
        assert (ev.type, ev.severity, ev.dedup_key) == (
            "job_failed",
            "error",
            f"job_failed:{job_id}",
        )


@pytest.mark.postgres
async def test_job_without_tenant_fails_cleanly(db: Database) -> None:
    services = make_services(db)
    async with db.session() as s:
        repo_row = RepositoryConfig(name="r", location="/nowhere", repo_id="x", passphrase_enc="")
        s.add(repo_row)
        await s.flush()
        job = BackupJob(name="j", schedule="* * * * *", repository_fk=repo_row.id, modules=["fake"])
        s.add(job)
        await s.flush()
        job_id = job.id
    run_id = await JobRunner(services).run_backup_job(job_id)
    async with db.session() as s:
        run = await s.get(JobRun, run_id)
        assert run is not None and run.status is RunStatus.FAILED
        assert "no Microsoft 365 tenant" in (run.error or "")


@pytest.mark.postgres
async def test_due_jobs(db: Database, tmp_path: Path) -> None:
    services = make_services(db)
    job_id = await seed_job(db, tmp_path, services, modules=["fake"])
    runner = JobRunner(services)
    assert await runner.due_jobs(datetime(2026, 12, 2, 22, 0)) == [job_id]
    assert await runner.due_jobs(datetime(2026, 12, 2, 22, 1)) == []


def test_is_due_and_selected() -> None:
    assert is_due("*/15 * * * *", datetime(2026, 1, 1, 10, 30, 42))
    assert not is_due("*/15 * * * *", datetime(2026, 1, 1, 10, 31))

    class Row:
        def __init__(self, ext: str) -> None:
            self.external_id = ext

    rows = [Row("a"), Row("b"), Row("c")]
    assert [r.external_id for r in selected(rows, None)] == ["a", "b", "c"]  # type: ignore[arg-type]
    assert [r.external_id for r in selected(rows, {"include": ["a", "b"], "exclude": ["b"]})] == [
        "a"
    ]  # type: ignore[arg-type]


@pytest.mark.postgres
async def test_job_fails_early_when_permissions_not_granted(db: Database, tmp_path: Path) -> None:
    services = make_services(db)
    job_id = await seed_job(db, tmp_path, services, modules=["fake"], granted=("Mail.Read",))
    run_id = await JobRunner(services).run_backup_job(job_id)
    async with db.session() as s:
        run = await s.get(JobRun, run_id)
        assert run is not None and run.status is RunStatus.FAILED
        assert run.error and "User.Read.All" in run.error and "Update permissions" in run.error
        assert run.stats["objects"] == []


@pytest.mark.postgres
async def test_job_runs_without_optional_permissions(
    db: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.fake_module import FakeModule

    monkeypatch.setattr(FakeModule, "optional_permissions", lambda self, config: {"User.Read.All"})
    services = make_services(db)
    job_id = await seed_job(db, tmp_path, services, modules=["fake"], granted=("Mail.Read",))
    run_id = await JobRunner(services).run_backup_job(job_id)
    async with db.session() as s:
        run = await s.get(JobRun, run_id)
        assert run is not None and run.status is RunStatus.SUCCESS, run.error


@pytest.mark.postgres
async def test_third_party_packages(client: httpx.AsyncClient) -> None:
    r = await client.get("/api/v1/system/third-party")
    assert r.status_code == 200
    names = {p["name"].lower(): p for p in r.json()}
    assert {"fastapi", "sqlalchemy", "httpx", "packaging"} <= set(names)
    assert names["fastapi"]["license"] == "MIT" and names["fastapi"]["part"] == "server"
    assert "pytest" not in names  # test tools do not ship
