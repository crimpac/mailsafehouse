"""Setup wizard API: connect the Microsoft 365 tenant.

``/setup/tenant/*`` connects (or reconnects) in one go, as the *Connect
tenant* page does. ``/setup/wizard/*`` is the first-run wizard: sign in once,
read the tenant, record choices, then apply them, all within the sign-in
session (see :mod:`mailsafehouse.setup.connect`). Polling and cancelling the
sign-in are shared.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from mailsafehouse.api.deps import AdminDep, ServicesDep, client_ip
from mailsafehouse.api.routes_notifications import _check_email
from mailsafehouse.core import settings_store
from mailsafehouse.core.audit import audit
from mailsafehouse.db.models import AppPurpose, Tenant
from mailsafehouse.setup import connect, wizard
from mailsafehouse.setup.devicecode import SETUP_SCOPES, DeviceCodeError
from mailsafehouse.setup.provision import DISPLAY_NAMES, AppPlan

router = APIRouter(prefix="/api/v1/setup", tags=["setup"])


class AppOut(BaseModel):
    """A stored app registration."""

    purpose: AppPurpose
    display_name: str
    client_id: str
    sp_object_id: str = Field(description="The enterprise application's object ID")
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
                    sp_object_id=a.sp_object_id or "",
                    cert_not_after=a.cert_not_after,
                    permissions=a.granted_permissions,
                )
                for a in sorted(tenant.apps, key=lambda a: list(AppPurpose).index(a.purpose))
            ],
        )
        if tenant
        else None,
        plan=_planned(plans),
        admin_scopes=[s.rsplit("/", 1)[-1] for s in SETUP_SCOPES],
        public_client_id=options.public_client_id,
    )


@router.get("/tenant", response_model=TenantSetupOut)
async def tenant_status(services: ServicesDep, _: AdminDep) -> TenantSetupOut:
    """Show the connected tenant, the wizard's progress and what it will do."""
    return await _view(services, await connect.session_state(services))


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


# --- first-run wizard ------------------------------------------------------------


class WizardOut(BaseModel):
    """The wizard's sign-in state and the choices made so far."""

    state: connect.ConnectState
    choices: wizard.WizardChoices
    plan: list[PlannedApp] = Field(description="What Apply will create, for the chosen modules")
    admin_scopes: list[str]
    server_time: datetime = Field(description="For the countdown: compare with session_expires_at")


class ChoicesIn(BaseModel):
    """What the admin chose on the wizard's screens."""

    modules: list[str] | None = None
    alert_method: wizard.AlertMethod | None = None
    recipients: list[str] = Field(default_factory=list, max_length=20)
    people: list[wizard.Person] = Field(default_factory=list, max_length=100)

    @field_validator("recipients")
    @classmethod
    def _recipients(cls, v: list[str]) -> list[str]:
        return list(dict.fromkeys(_check_email(r) for r in v if r.strip()))


def _session_ended(exc: connect.SessionEndedError) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, str(exc))


def _planned(plans: list[AppPlan]) -> list[PlannedApp]:
    return [
        PlannedApp(
            purpose=p.purpose,
            display_name=DISPLAY_NAMES[p.purpose],
            permissions=sorted(p.app_permissions),
            delegated_scopes=list(p.delegated_scopes),
        )
        for p in plans
    ]


async def _wizard_view(services: ServicesDep, state: connect.ConnectState) -> WizardOut:
    choices = await wizard.load(services)
    configs = await wizard.chosen_configs(services, choices)
    return WizardOut(
        state=state,
        choices=choices,
        plan=_planned(connect.plans(services, configs, services.settings.base_url)),
        admin_scopes=[s.rsplit("/", 1)[-1] for s in SETUP_SCOPES],
        server_time=datetime.now(UTC),
    )


@router.get("/wizard", response_model=WizardOut)
async def wizard_status(services: ServicesDep, _: AdminDep) -> WizardOut:
    """The sign-in session (with its deadline) and the choices so far."""
    return await _wizard_view(services, await connect.session_state(services))


@router.post("/wizard/sign-in", response_model=WizardOut)
async def wizard_sign_in(request: Request, services: ServicesDep, principal: AdminDep) -> WizardOut:
    """Start the wizard's device code sign-in; poll with ``/setup/tenant/poll``."""
    try:
        state = await connect.start(services, principal.username, mode="wizard")
    except DeviceCodeError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    async with services.db.session() as s:
        await audit(s, principal.username, "setup.tenant.code_issued", ip=client_ip(request))
    return await _wizard_view(services, state)


@router.post("/wizard/discover", response_model=wizard.Discovery)
async def wizard_discover(services: ServicesDep, _: AdminDep) -> wizard.Discovery:
    """Read the tenant (organization, licences, earlier apps). Changes nothing there."""
    try:
        return await wizard.discover(services)
    except connect.SessionEndedError as exc:
        raise _session_ended(exc) from exc


@router.get("/wizard/people", response_model=list[wizard.Person])
async def wizard_people(
    services: ServicesDep, _: AdminDep, q: Annotated[str, Query(max_length=100)] = ""
) -> list[wizard.Person]:
    """Find people in the tenant by name or email address."""
    try:
        return await wizard.search_people(services, q)
    except connect.SessionEndedError as exc:
        raise _session_ended(exc) from exc


@router.put("/wizard/choices", response_model=WizardOut)
async def wizard_choices(body: ChoicesIn, services: ServicesDep, _: AdminDep) -> WizardOut:
    """Record the admin's choices. Nothing is created until Apply."""
    unknown = sorted(set(body.modules or []) - set(services.registry.ids()))
    if unknown:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, f"unknown module(s): {', '.join(unknown)}"
        )
    choices = await wizard.load(services)
    choices.modules = body.modules
    choices.alert_method = body.alert_method
    choices.recipients = body.recipients
    choices.people = body.people
    await wizard.save(services, choices)
    return await _wizard_view(services, await connect.session_state(services))


@router.post("/wizard/apply", response_model=WizardOut)
async def wizard_apply(request: Request, services: ServicesDep, principal: AdminDep) -> WizardOut:
    """Switch on the chosen modules, create everything in the tenant, end the sign-in."""
    try:
        state = await connect.apply(
            services, before=lambda: wizard.enable_chosen_modules(services, principal.username)
        )
    except connect.SessionEndedError as exc:
        raise _session_ended(exc) from exc
    async with services.db.session() as s:
        await audit(s, principal.username, "setup.wizard.apply", ip=client_ip(request))
    return await _wizard_view(services, state)
