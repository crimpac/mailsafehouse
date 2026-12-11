from pathlib import Path

import procrastinate.exceptions
import pytest

from mailsafehouse.db.models import JobRun, RepositoryConfig, RunKind, RunStatus
from mailsafehouse.db.session import Database
from tests.helpers import admin_client

pytestmark = pytest.mark.postgres


async def test_jobs_crud_and_run_now(db: Database, tmp_path: Path) -> None:
    queued: list[tuple[int, str]] = []

    async def enqueue(job_id: int, who: str) -> None:
        if (job_id, who) in queued:
            raise procrastinate.exceptions.AlreadyEnqueued("x")
        queued.append((job_id, who))

    async with db.session() as s:
        repo = RepositoryConfig(name="r", location=str(tmp_path), repo_id="abc", passphrase_enc="x")
        s.add(repo)
        await s.flush()
        repo_id = repo.id

    async with admin_client(db, enqueue_factory=enqueue) as (c, _):
        base = {"name": "Nightly", "repository_id": repo_id, "modules": ["fake"]}
        bad = await c.post("/api/v1/jobs", json=base | {"schedule": "every night"})
        assert bad.status_code == 422 and "cron" in bad.text
        assert (await c.post("/api/v1/jobs", json=base | {"modules": ["nope"]})).status_code == 422
        assert (await c.post("/api/v1/jobs", json=base | {"repository_id": 999})).status_code == 422

        r = await c.post("/api/v1/jobs", json=base | {"schedule": "0  22 * * *"})
        assert r.status_code == 201, r.text
        job = r.json()
        assert job["schedule"] == "0 22 * * *" and job["next_run_at"] and job["last_run"] is None
        assert (await c.post("/api/v1/jobs", json=base)).status_code == 409

        r = await c.put(f"/api/v1/jobs/{job['id']}", json=base | {"enabled": False})
        assert r.status_code == 200 and r.json()["next_run_at"] is None

        assert (await c.post(f"/api/v1/jobs/{job['id']}/run")).status_code == 202
        assert len(queued) == 1 and queued[0][0] == job["id"]
        assert (await c.post(f"/api/v1/jobs/{job['id']}/run")).status_code == 409

        async with db.session() as s:
            s.add(
                JobRun(
                    job_fk=job["id"],
                    kind=RunKind.BACKUP,
                    status=RunStatus.SUCCESS,
                    stats={"totals": {"new": 3}},
                )
            )
        listed = (await c.get("/api/v1/jobs")).json()
        assert listed[0]["last_run"]["status"] == "success"
        runs = (await c.get(f"/api/v1/runs?job_id={job['id']}")).json()
        assert runs[0]["stats"] == {"totals": {"new": 3}}
        assert runs[0]["job_name"] == job["name"]
        assert (await c.get("/api/v1/runs?active=true")).json() == []
        assert (await c.get(f"/api/v1/runs/{runs[0]['id']}")).json()["id"] == runs[0]["id"]

        assert (await c.delete(f"/api/v1/jobs/{job['id']}")).status_code == 204
        assert (await c.get("/api/v1/jobs")).json() == []
        # The run history stays (job_fk is set to NULL).
        assert len((await c.get("/api/v1/runs")).json()) == 1
