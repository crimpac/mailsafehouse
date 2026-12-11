"""Notification settings, test email, Exchange setup script and recent alerts."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request, status
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import select

from mailsafehouse.api.deps import AdminDep, ServicesDep, ViewerDep, client_ip
from mailsafehouse.core import settings_store
from mailsafehouse.core.audit import audit
from mailsafehouse.db.models import AppPurpose, AppRegistration, Event, Tenant
from mailsafehouse.notify.delivery import send_test
from mailsafehouse.notify.senders import SendError
from mailsafehouse.notify.settings import NotificationSettings
from mailsafehouse.setup.provision import DISPLAY_NAMES

router = APIRouter(prefix="/api/v1", tags=["notifications"])

EMAIL_RE = re.compile(r"^[A-Za-z0-9.!#$%&*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$")
# Historic name: it already exists in connected tenants, and the script finds it by name.
SCOPE_NAME = "Simple365Backup sender"


def _check_email(value: str) -> str:
    value = value.strip()
    if value and not EMAIL_RE.match(value):
        raise ValueError(f"{value!r} is not an email address")
    return value


class NotificationsIn(NotificationSettings):
    """Settings to save. ``smtp_password``: omit to keep, empty string to clear."""

    smtp_password: str | None = Field(None, max_length=512)

    @field_validator("recipients")
    @classmethod
    def _recipients(cls, v: list[str]) -> list[str]:
        out = [_check_email(r) for r in v if r.strip()]
        if len(out) > 50:
            raise ValueError("at most 50 recipients")
        return list(dict.fromkeys(out))

    @field_validator("graph_sender", "smtp_from")
    @classmethod
    def _address(cls, v: str) -> str:
        return _check_email(v)

    @model_validator(mode="after")
    def _needs_recipients(self) -> NotificationsIn:
        if self.enabled and not self.recipients:
            raise ValueError("add at least one recipient, or turn email notifications off")
        return self


class NotificationsOut(NotificationSettings):
    """Saved settings plus what the page needs to explain the Exchange step."""

    has_smtp_password: bool
    suggested_sender: str
    notifications_app: dict[str, str] | None
    exchange_script: str


class TestIn(BaseModel):
    """Which method to test."""

    method: Literal["graph", "smtp"]


class EventOut(BaseModel):
    """A recorded event and its email delivery state."""

    id: int
    created_at: datetime
    event_type: str = Field(serialization_alias="type")
    severity: str
    subject: str
    body: dict[str, Any]
    delivery_status: str
    delivered_at: datetime | None
    delivery_error: str | None
    delivery_attempts: int


def exchange_script(sender: str, app_id: str, sp_object_id: str) -> str:
    """Build the one-time Exchange Online PowerShell for scoped Mail.Send.

    Every step checks whether its object exists, so the script can be run
    again safely. ``sender`` was validated as an email address, which
    cannot contain a quote.

    Args:
        sender: Shared mailbox to send as.
        app_id: Notifications app's application ID.
        sp_object_id: Its enterprise application (service principal) object ID.

    Returns:
        The script.
    """
    alias = sender.split("@")[0]
    name = DISPLAY_NAMES[AppPurpose.NOTIFICATIONS]
    return f"""# Run once in PowerShell as an Exchange administrator.
# Needs the module:  Install-Module ExchangeOnlineManagement
Connect-ExchangeOnline

$sender = '{sender}'
$appId  = '{app_id}'

# 1. Shared mailbox to send from (needs no licence). Only a mailbox created
#    here is hidden from the address book; an existing one is left as it is.
if (-not (Get-Mailbox -Identity $sender -ErrorAction SilentlyContinue)) {{
    New-Mailbox -Shared -Name 'Backup Alerts' -Alias '{alias}' -PrimarySmtpAddress $sender
    Set-Mailbox -Identity $sender -HiddenFromAddressListsEnabled $true
}}

# 2. Make the Notifications app known to Exchange.
if (-not (Get-ServicePrincipal -Identity $appId -ErrorAction SilentlyContinue)) {{
    New-ServicePrincipal -AppId $appId -ObjectId '{sp_object_id}' -DisplayName '{name}'
}}

# 3. Allow it to send as this one mailbox only. The scope must match the
#    mailbox's *primary* address, which may differ from the one entered.
$primary = (Get-Mailbox -Identity $sender).PrimarySmtpAddress.ToString()
if ($primary -ne $sender) {{
    Write-Warning ("The mailbox's primary address is $primary. " +
        "Enter that as 'Send as' in Mail Safehouse.")
}}
$filter = "PrimarySmtpAddress -eq '$primary'"
if (Get-ManagementScope -Identity '{SCOPE_NAME}' -ErrorAction SilentlyContinue) {{
    Set-ManagementScope -Identity '{SCOPE_NAME}' -RecipientRestrictionFilter $filter
}} else {{
    New-ManagementScope -Name '{SCOPE_NAME}' -RecipientRestrictionFilter $filter
}}
$existing = Get-ManagementRoleAssignment -Role 'Application Mail.Send' |
    Where-Object {{ $_.CustomResourceScope -eq '{SCOPE_NAME}' }}
if (-not $existing) {{
    New-ManagementRoleAssignment -App $appId -Role 'Application Mail.Send' `
        -CustomResourceScope '{SCOPE_NAME}'
}}

# 4. Check: the row for 'Application Mail.Send' should say InScope True.
Test-ServicePrincipalAuthorization -Identity $appId -Resource $primary
"""


async def _out(services: Any, s: Any, cfg: NotificationSettings) -> NotificationsOut:
    secrets = await settings_store.load_secrets(s, NotificationSettings.key, services.secrets)
    row = (
        await s.execute(
            select(Tenant, AppRegistration)
            .outerjoin(
                AppRegistration,
                (AppRegistration.tenant_fk == Tenant.id)
                & (AppRegistration.purpose == AppPurpose.NOTIFICATIONS),
            )
            .order_by(Tenant.id)
        )
    ).first()
    tenant, app = (row[0], row[1]) if row else (None, None)
    suggested = f"backup-alerts@{tenant.default_domain}" if tenant and tenant.default_domain else ""
    sender = cfg.graph_sender or suggested
    script = (
        exchange_script(sender, app.client_id, app.sp_object_id)
        if app and app.sp_object_id and sender
        else ""
    )
    return NotificationsOut(
        **cfg.model_dump(),
        has_smtp_password=bool(secrets.get("smtp_password")),
        suggested_sender=suggested,
        notifications_app={"client_id": app.client_id, "sp_object_id": app.sp_object_id}
        if app
        else None,
        exchange_script=script,
    )


@router.get("/settings/notifications", response_model=NotificationsOut)
async def get_notifications(services: ServicesDep, _: AdminDep) -> NotificationsOut:
    """Return notification settings (the SMTP password is never returned)."""
    async with services.db.session() as s:
        cfg = await settings_store.load(s, NotificationSettings)
        return await _out(services, s, cfg)


@router.put("/settings/notifications", response_model=NotificationsOut)
async def put_notifications(
    body: NotificationsIn, request: Request, services: ServicesDep, principal: AdminDep
) -> NotificationsOut:
    """Save notification settings."""
    cfg = NotificationSettings(**body.model_dump(exclude={"smtp_password"}))
    async with services.db.session() as s:
        await settings_store.save(s, cfg)
        if body.smtp_password is not None:
            secrets = await settings_store.load_secrets(s, cfg.key, services.secrets)
            secrets["smtp_password"] = body.smtp_password
            await settings_store.save_secrets(s, cfg.key, secrets, services.secrets)
        await audit(
            s,
            principal.username,
            "settings.notifications",
            details=cfg.model_dump() | {"smtp_password_changed": body.smtp_password is not None},
            ip=client_ip(request),
        )
        return await _out(services, s, cfg)


@router.post("/settings/notifications/test")
async def test_notifications(
    body: TestIn, request: Request, services: ServicesDep, principal: AdminDep
) -> dict[str, str]:
    """Send a test email to the saved recipients with one method."""
    async with services.db.session() as s:
        cfg = await settings_store.load(s, NotificationSettings)
    try:
        await send_test(services, cfg, body.method)
    except SendError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc
    finally:
        async with services.db.session() as s:
            await audit(
                s,
                principal.username,
                "settings.notifications.test",
                details={"method": body.method},
                ip=client_ip(request),
            )
    return {"status": "sent"}


@router.get("/events", response_model=list[EventOut])
async def list_events(
    services: ServicesDep, _: ViewerDep, limit: int = Query(50, ge=1, le=500)
) -> list[EventOut]:
    """List recent events with their email delivery state, newest first."""
    async with services.db.session() as s:
        rows = (await s.execute(select(Event).order_by(Event.id.desc()).limit(limit))).scalars()
        return [
            EventOut(
                id=e.id,
                created_at=e.created_at,
                event_type=e.type,
                severity=e.severity,
                subject=e.subject,
                body=dict(e.body or {}),
                delivery_status=e.delivery_status,
                delivered_at=e.delivered_at,
                delivery_error=e.delivery_error,
                delivery_attempts=e.delivery_attempts,
            )
            for e in rows
        ]
