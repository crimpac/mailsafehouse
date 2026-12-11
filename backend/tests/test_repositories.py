from pathlib import Path

import pytest
from sqlalchemy import select

from mailsafehouse.api.routes_repositories import resolve_location
from mailsafehouse.core.config import Settings
from mailsafehouse.db.models import AuditLog, RepositoryConfig
from mailsafehouse.db.session import Database
from tests.conftest import TEST_DB
from tests.helpers import admin_client

PASS = "correct horse battery"


def test_location_must_stay_in_volume(tmp_path: Path) -> None:
    assert resolve_location(tmp_path, "") == tmp_path.resolve()
    assert resolve_location(tmp_path, "nas/primary") == (tmp_path / "nas/primary").resolve()
    assert resolve_location(tmp_path, str(tmp_path / "x")) == (tmp_path / "x").resolve()
    for bad in ("../elsewhere", "/etc", "nas/../../up"):
        with pytest.raises(ValueError, match="backup volume"):
            resolve_location(tmp_path, bad)


@pytest.mark.postgres
async def test_create_connect_and_recovery_kit(db: Database, tmp_path: Path) -> None:
    async with admin_client(db) as (c, services):
        services.settings = Settings(
            database_url=TEST_DB,  # type: ignore[arg-type]
            base_url="https://backup.test",
            repository_path=tmp_path,
        )
        r = await c.post("/api/v1/repositories", json={"passphrase": "short", "location": "a"})
        assert r.status_code == 422 and "12 characters" in r.text
        r = await c.post("/api/v1/repositories", json={"passphrase": PASS, "location": "../x"})
        assert r.status_code == 422 and "backup volume" in r.text

        r = await c.post("/api/v1/repositories", json={"passphrase": PASS, "location": "primary"})
        assert r.status_code == 201, r.text
        created = r.json()
        assert created["location"] == str((tmp_path / "primary").resolve())
        assert created["blobs"] == 0 and created["error"] is None
        kit = created["recovery_kit"]
        assert PASS in kit and created["repo_id"] in kit and '"argon2id"' in kit
        assert (tmp_path / "primary" / "config").is_file()

        # The same folder or name cannot be added twice.
        again = await c.post(
            "/api/v1/repositories", json={"passphrase": PASS, "location": "primary"}
        )
        assert again.status_code == 409

        # A non-empty folder that is not a repository is refused for "create".
        (tmp_path / "junk").mkdir()
        (tmp_path / "junk" / "file.txt").write_text("x")
        r = await c.post(
            "/api/v1/repositories",
            json={"name": "Junk", "passphrase": PASS, "location": "junk"},
        )
        assert r.status_code == 422 and "not empty" in r.text

        listed = (await c.get("/api/v1/repositories")).json()
        assert [x["repo_id"] for x in listed] == [created["repo_id"]]

        r = await c.get(f"/api/v1/repositories/{created['id']}/recovery-kit")
        assert r.status_code == 200 and PASS in r.text
        assert "attachment" in r.headers["content-disposition"]
        assert r.headers["cache-control"] == "no-store"

        # Disaster recovery: the server forgets it, then connects the existing repository.
        async with db.session() as s:
            await s.execute(RepositoryConfig.__table__.delete())
        services._repos.clear()
        wrong = await c.post(
            "/api/v1/repositories",
            json={"mode": "connect", "passphrase": "not the passphrase", "location": "primary"},
        )
        assert wrong.status_code == 422
        r = await c.post(
            "/api/v1/repositories",
            json={"mode": "connect", "passphrase": PASS, "location": "primary"},
        )
        assert r.status_code == 201 and r.json()["repo_id"] == created["repo_id"]

    async with db.session() as s:
        actions = [a.action for a in (await s.execute(select(AuditLog))).scalars()]
    assert {"repository.create", "repository.recovery_kit", "repository.connect"} <= set(actions)
