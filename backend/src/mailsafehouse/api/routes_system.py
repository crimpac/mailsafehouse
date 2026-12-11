"""Health and system information endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from mailsafehouse import __version__
from mailsafehouse.api.deps import ServicesDep, ViewerDep
from mailsafehouse.auth.local import has_local_admin
from mailsafehouse.core.third_party import server_packages
from mailsafehouse.db.models import Tenant

router = APIRouter(tags=["system"])


class Health(BaseModel):
    """Health check result."""

    status: str
    database: bool


class SystemInfo(BaseModel):
    """Basic facts the web UI needs before sign-in."""

    version: str
    modules_installed: list[str]
    module_names: list[str] = Field(description="Display names of ``modules_installed``, in order")
    setup_complete: bool
    has_admin: bool
    tenant_connected: bool
    timezone: str


@router.get("/healthz", response_model=Health)
async def healthz(services: ServicesDep, response: Response) -> Health:
    """Report whether the API and its database are working.

    Used by Docker health checks and external monitors. Returns 503 if the
    database is unreachable.
    """
    db_ok = await services.db.ping()
    if not db_ok:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return Health(status="ok" if db_ok else "degraded", database=db_ok)


@router.get("/api/v1/system", response_model=SystemInfo)
async def system_info(services: ServicesDep) -> SystemInfo:
    """Return version, installed modules and setup progress."""
    async with services.db.session() as s:
        has_admin = await has_local_admin(s)
        tenant = (await s.execute(select(func.count()).select_from(Tenant))).scalar_one() > 0
    return SystemInfo(
        version=__version__,
        modules_installed=services.registry.ids(),
        module_names=[services.registry.info(m).display_name for m in services.registry.ids()],
        setup_complete=has_admin and tenant,
        has_admin=has_admin,
        tenant_connected=tenant,
        timezone=services.settings.timezone,
    )


class ThirdPartyPackage(BaseModel):
    """An open-source package the server runs with."""

    name: str
    version: str
    license: str = Field(description="SPDX expression where the package gives one")
    url: str
    part: str = Field(description="Always ``server`` here")


@router.get("/api/v1/system/third-party", response_model=list[ThirdPartyPackage])
async def third_party(_: ViewerDep) -> list[ThirdPartyPackage]:
    """List the Python packages this server runs with, as installed, for the About page."""
    return [ThirdPartyPackage(**p) for p in server_packages()]
