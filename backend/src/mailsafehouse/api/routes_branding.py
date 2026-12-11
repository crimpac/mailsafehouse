"""Branding: read publicly (the sign-in page needs it), change as admin."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, File, HTTPException, Request, Response, UploadFile, status
from sqlalchemy import select

from mailsafehouse.api.deps import AdminDep, ServicesDep, client_ip
from mailsafehouse.core import settings_store
from mailsafehouse.core.audit import audit
from mailsafehouse.core.branding import (
    ASSET_KEYS,
    MAX_IMAGE_BYTES,
    Branding,
    BrandingError,
    save_asset,
)
from mailsafehouse.db.models import Asset

router = APIRouter(prefix="/api/v1/branding", tags=["branding"])


class BrandingOut(Branding):
    """Branding plus URLs of uploaded images (``None`` when not set)."""

    logo_url: str | None
    logo_dark_url: str | None
    favicon_url: str | None


async def _out(services: ServicesDep) -> BrandingOut:
    async with services.db.session() as s:
        branding = await settings_store.load(s, Branding)
        assets = {a.key: a.sha256 for a in (await s.execute(select(Asset))).scalars()}

    def url(key: str) -> str | None:
        """Versioned URL so browsers can cache aggressively."""
        return f"/api/v1/branding/assets/{key}?v={assets[key][:12]}" if key in assets else None

    return BrandingOut(
        **branding.model_dump(),
        logo_url=url("logo"),
        logo_dark_url=url("logo_dark"),
        favicon_url=url("favicon"),
    )


@router.get("", response_model=BrandingOut)
async def get_branding(services: ServicesDep) -> BrandingOut:
    """Return branding. Public: the sign-in page uses it."""
    return await _out(services)


@router.put("", response_model=BrandingOut)
async def put_branding(
    body: Branding, request: Request, services: ServicesDep, principal: AdminDep
) -> BrandingOut:
    """Change product name, colours and texts."""
    async with services.db.session() as s:
        await settings_store.save(s, body)
        await audit(
            s,
            principal.username,
            "settings.branding",
            details=body.model_dump(mode="json"),
            ip=client_ip(request),
        )
    return await _out(services)


@router.get("/assets/{key}", include_in_schema=True)
async def get_asset(key: str, services: ServicesDep) -> Response:
    """Return an uploaded logo or favicon. Public."""
    async with services.db.session() as s:
        asset = await s.get(Asset, key)
    if asset is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not set")
    headers = {
        "Cache-Control": "public, max-age=86400",
        "X-Content-Type-Options": "nosniff",
        # Even if an SVG is opened directly, nothing in it can run.
        "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox",
    }
    return Response(asset.data, media_type=asset.content_type, headers=headers)


@router.put("/assets/{key}", response_model=BrandingOut)
async def put_asset(
    key: str,
    file: Annotated[UploadFile, File(description="PNG, JPEG, WebP, ICO or SVG, max 512 KiB")],
    request: Request,
    services: ServicesDep,
    principal: AdminDep,
) -> BrandingOut:
    """Upload the logo (``logo``, ``logo_dark``) or ``favicon``."""
    if key not in ASSET_KEYS:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, f"unknown asset; use one of {', '.join(ASSET_KEYS)}"
        )
    data = await file.read(MAX_IMAGE_BYTES + 1)
    async with services.db.session() as s:
        try:
            asset = await save_asset(s, key, data)
        except BrandingError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
        await audit(
            s,
            principal.username,
            "settings.branding.asset",
            target=key,
            details={"content_type": asset.content_type, "bytes": len(data)},
            ip=client_ip(request),
        )
    return await _out(services)


@router.delete("/assets/{key}", response_model=BrandingOut)
async def delete_asset(
    key: str, request: Request, services: ServicesDep, principal: AdminDep
) -> BrandingOut:
    """Remove an uploaded image (the default is used again)."""
    async with services.db.session() as s:
        asset = await s.get(Asset, key)
        if asset is not None:
            await s.delete(asset)
            await audit(
                s,
                principal.username,
                "settings.branding.asset_removed",
                target=key,
                ip=client_ip(request),
            )
    return await _out(services)
