from pathlib import Path

import pytest

from mailsafehouse.api.app import create_app
from mailsafehouse.core.config import Settings
from tests.helpers import api_client, make_services


@pytest.fixture
def web_dir(tmp_path: Path) -> Path:
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<!doctype html><title>ui</title>")
    (tmp_path / "assets" / "app-123.js").write_text("console.log(1)")
    (tmp_path / "favicon.svg").write_text("<svg/>")
    (tmp_path.parent / "secret.txt").write_text("nope")
    return tmp_path


def _services(web_dir: Path):  # type: ignore[no-untyped-def]
    services = make_services(None)  # type: ignore[arg-type]
    services.settings = Settings(base_url="https://backup.test", web_dir=web_dir)
    return services


async def test_serves_spa_with_csp(web_dir: Path) -> None:
    async with api_client(_services(web_dir)) as c:
        r = await c.get("/users")
        assert r.status_code == 200 and "<title>ui</title>" in r.text
        assert "script-src 'self'" in r.headers["content-security-policy"]
        assert r.headers["cache-control"] == "no-cache"
        assert (await c.get("/assets/app-123.js")).text == "console.log(1)"
        assert (await c.get("/favicon.svg")).text == "<svg/>"
        # No escaping the web directory, and unknown API paths stay JSON 404s.
        assert "nope" not in (await c.get("/..%2Fsecret.txt")).text
        r = await c.get("/api/v1/nothing-here")
        assert r.status_code == 404 and r.json()["detail"]


def test_api_only_without_web_dir() -> None:
    services = make_services(None)  # type: ignore[arg-type]
    paths = {getattr(r, "path", "") for r in create_app(services).routes}
    assert "/{path:path}" not in paths
