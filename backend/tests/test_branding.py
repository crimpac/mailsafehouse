import pytest

from mailsafehouse.core.branding import Branding, BrandingError, sniff_image
from mailsafehouse.db.session import Database
from tests.helpers import admin_client, api_client, make_services

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def test_sniff_image_types() -> None:
    assert sniff_image(PNG) == "image/png"
    assert sniff_image(b"\xff\xd8\xff\xe0" + b"0" * 10) == "image/jpeg"
    assert sniff_image(b'<svg xmlns="http://www.w3.org/2000/svg"><rect/></svg>') == "image/svg+xml"
    for bad in (
        b"<svg><script>alert(1)</script></svg>",
        b'<svg onload="alert(1)"></svg>',
        b'<svg><image href="https://evil.example/x.png"/></svg>',
        b"GIF89a....",
        b"",
    ):
        with pytest.raises(BrandingError):
            sniff_image(bad)
    with pytest.raises(BrandingError, match="larger"):
        sniff_image(PNG + b"\x00" * 600_000)


def test_branding_validation() -> None:
    assert Branding(primary_color="#ABCDEF").primary_color == "#abcdef"
    with pytest.raises(ValueError):
        Branding(primary_color="blue")
    with pytest.raises(ValueError):
        Branding(support_email="not-an-email")


@pytest.mark.postgres
async def test_branding_api(db: Database) -> None:
    services = make_services(db)
    async with api_client(services) as anon:
        defaults = (await anon.get("/api/v1/branding")).json()
        assert defaults["product_name"] == "Mail Safehouse" and defaults["logo_url"] is None
        assert (await anon.put("/api/v1/branding", json={"product_name": "X"})).status_code == 401

    async with admin_client(db) as (c, _):
        r = await c.put(
            "/api/v1/branding", json={"product_name": "Contoso Backup", "primary_color": "#112233"}
        )
        assert r.status_code == 200 and r.json()["product_name"] == "Contoso Backup"
        assert (await c.put("/api/v1/branding", json={"primary_color": "red"})).status_code == 422

        r = await c.put(
            "/api/v1/branding/assets/logo", files={"file": ("logo.png", PNG, "image/png")}
        )
        assert r.status_code == 200
        url = r.json()["logo_url"]
        assert url.startswith("/api/v1/branding/assets/logo?v=")
        bad = await c.put(
            "/api/v1/branding/assets/logo",
            files={"file": ("x.svg", b"<svg><script/></svg>", "image/svg+xml")},
        )
        assert bad.status_code == 422

    async with api_client(services) as anon:
        img = await anon.get(url)
        assert img.content == PNG and img.headers["content-type"] == "image/png"
        assert "sandbox" in img.headers["content-security-policy"]
        assert (await anon.get("/api/v1/branding")).json()["product_name"] == "Contoso Backup"
