"""Setup wizard API: connect the Microsoft 365 tenant."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from mailsafehouse.api.deps import AdminDep, ServicesDep, client_ip
from mailsafehouse.core import settings_store
from mailsafehouse.core.audit import audit
from mailsafehouse.db.models import AppPurpose, Tenant
from mailsafehouse.setup import connect
from mailsafehouse.setup.devicecode import SETUP_SCOPES, DeviceCodeError
from mailsafehouse.setup.provision import DISPLAY_NAMES

router = APIRouter(prefix="/api/v1/setup", tags=["setup"])


class AppOut(BaseModel):
    """A stored app registration."""

    purpose: AppPurpose
    display_name: str
    client_id: str
    cert_not_after: datetime
    permissions: list[str]


class TenantOut(BaseModel):
    """The connected tenant."""

    tenant_id: str
    display_name: str
    default_domain: str
    apps: list[AppOut]


class PlannedApp(BaseModel):
    """An app the wizard will create or update, and what it will be allowed to do."""

    purpose: AppPurpose
    display_name: str
    permissions: list[str]
    delegated_scopes: list[str]


class TenantSetupOut(BaseModel):
    """Everything the "Connect tenant" page shows."""

    state: connect.ConnectState
    tenant: TenantOut | None
    plan: list[PlannedApp]
    admin_scopes: list[str]
    public_client_id: str


async def _view(services: ServicesDep, state: connect.ConnectState) -> TenantSetupOut:
    async with services.db.session() as s:
        tenant = (
            await s.execute(select(Tenant).options(selectinload(Tenant.apps)).limit(1))
        ).scalar_one_or_none()
        options = await settings_store.load(s, connect.SetupOptions)
    plans = connect.plans(
        services, await connect.enabled_modules(services), services.settings.base_url
    )
    return TenantSetupOut(
        state=state,
        tenant=TenantOut(
            tenant_id=tenant.tenant_id,
            display_name=tenant.display_name,
            default_domain=tenant.default_domain,
            apps=[
                AppOut(
                    purpose=a.purpose,
                    display_name=DISPLAY_NAMES[a.purpose],
                    client_id=a.client_id,
                    cert_not_after=a.cert_not_after,
                    permissions=a.granted_permissions,
                )
                for a in sorted(tenant.apps, key=lambda a: list(AppPurpose).index(a.purpose))
            ],
        )
        if tenant
        else None,
        plan=[
            PlannedApp(
                purpose=p.purpose,
                display_name=DISPLAY_NAMES[p.purpose],
                permissions=sorted(p.app_permissions),
                delegated_scopes=list(p.delegated_scopes),
            )
            for p in plans
        ],
        admin_scopes=[s.rsplit("/", 1)[-1] for s in SETUP_SCOPES],
        public_client_id=options.public_client_id,
    )


@router.get("/tenant", response_model=TenantSetupOut)
async def tenant_status(services: ServicesDep, _: AdminDep) -> TenantSetupOut:
    """Show the connected tenant, the wizard's progress and what it will do."""
    return await _view(services, await connect.load_state(services))


@router.post("/tenant/connect", response_model=TenantSetupOut)
async def start_connect(
    request: Request, services: ServicesDep, principal: AdminDep
) -> TenantSetupOut:
    """Start a device code sign-in for a tenant administrator."""
    try:
        state = await connect.start(services, principal.username)
    except DeviceCodeError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    async with services.db.session() as s:
        await audit(s, principal.username, "setup.tenant.code_issued", ip=client_ip(request))
    return await _view(services, state)


@router.post("/tenant/poll", response_model=TenantSetupOut)
async def poll_connect(services: ServicesDep, _: AdminDep) -> TenantSetupOut:
    """Check whether the admin has signed in; report provisioning progress."""
    return await _view(services, await connect.poll(services))


@router.post("/tenant/cancel", response_model=TenantSetupOut)
async def cancel_connect(services: ServicesDep, _: AdminDep) -> TenantSetupOut:
    """Abandon a pending sign-in."""
    return await _view(services, await connect.cancel(services))
