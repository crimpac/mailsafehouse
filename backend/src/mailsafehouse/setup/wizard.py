"""The setup wizard: what it found in the tenant and what the admin chose.

The wizard signs in once (:func:`mailsafehouse.setup.connect.start` with
``mode="wizard"``), reads the tenant here, lets the admin choose modules,
alerts and people, and only then creates anything
(:func:`mailsafehouse.setup.connect.apply`). Everything on this page is
read-only towards Microsoft 365, and runs on the session's delegated token
(``Organization.Read.All``, ``User.ReadBasic.All``, ``User.Read``).

The choices and what discovery found are stored (``setup.wizard``), so a
reload, a restart or a new sign-in resumes where the admin left off. The
token itself never is.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from mailsafehouse.core import settings_store
from mailsafehouse.core.audit import audit
from mailsafehouse.core.services import Services
from mailsafehouse.db.models import AppPurpose, ModuleState, UserRole
from mailsafehouse.graph.auth import StaticToken
from mailsafehouse.graph.client import GraphClient
from mailsafehouse.setup import connect

AlertMethod = Literal["mailbox", "smtp", "later"]


class Licence(BaseModel):
    """A licence (SKU) in use in the tenant."""

    sku: str = Field(description="Microsoft's part number, e.g. O365_BUSINESS_PREMIUM")
    in_use: int = Field(description="Seats assigned")
    exchange: bool = Field(description="Includes Exchange Online")
    files: bool = Field(description="Includes SharePoint Online or OneDrive")


class Discovery(BaseModel):
    """What the wizard found in the tenant. Licence counts are seats, not mailboxes."""

    tenant_id: str
    organization: str
    domains: list[str] = Field(description="Verified domains, default first")
    admin_name: str
    admin_upn: str
    admin_email: str = Field(description="Where alerts go by default; may be empty")
    licences: list[Licence]
    existing_apps: list[AppPurpose] = Field(
        description="Mail Safehouse apps from an earlier install, to be reused"
    )
    suggested_modules: list[str]


class Person(BaseModel):
    """Someone in the tenant, and the role the admin gives them."""

    id: str = Field(description="Entra object ID")
    name: str
    upn: str
    email: str = ""
    role: UserRole = UserRole.OPERATOR


class WizardChoices(settings_store.SettingsGroup):
    """The admin's choices so far (none of them carried out until Apply)."""

    key = "setup.wizard"

    discovery: Discovery | None = None
    modules: list[str] | None = Field(
        default=None, description="Modules to enable; None until the admin chooses"
    )
    alert_method: AlertMethod | None = None
    recipients: list[str] = Field(default_factory=list)
    people: list[Person] = Field(default_factory=list)


async def load(services: Services) -> WizardChoices:
    """Return the stored choices.

    Args:
        services: Process services.

    Returns:
        The choices (defaults when none were made).
    """
    async with services.db.session() as s:
        return await settings_store.load(s, WizardChoices)


async def save(services: Services, choices: WizardChoices) -> None:
    """Store the choices.

    Args:
        services: Process services.
        choices: The choices to keep.
    """
    async with services.db.session() as s:
        await settings_store.save(s, choices)


def _workloads(plans: list[dict[str, Any]]) -> tuple[bool, bool]:
    """Whether a licence's service plans include Exchange, and SharePoint/OneDrive."""
    names = [str(p.get("servicePlanName", "")) for p in plans if p.get("appliesTo") != "Company"]
    exchange = any(n.startswith("EXCHANGE_S_") for n in names)
    files = any(
        (n.startswith("SHAREPOINT") and n != "SHAREPOINTWAC") or n.startswith("ONEDRIVE")
        for n in names
    )
    return exchange, files


async def discover(services: Services) -> Discovery:
    """Read the tenant with the wizard's sign-in, and remember what was found.

    Args:
        services: Process services.

    Returns:
        What was found.

    Raises:
        connect.SessionEndedError: If the sign-in session is over.
    """
    token = await connect.session_token(services)
    async with GraphClient(StaticToken(token)) as graph:
        org = (await graph.get_json("organization"))["value"][0]
        me = await graph.get_json("me", params={"$select": "displayName,userPrincipalName,mail"})
        skus = (await graph.get_json("subscribedSkus"))["value"]
        existing = []
        for purpose in AppPurpose:
            apps = await graph.get_json(
                "applications",
                params={
                    "$filter": f"tags/any(t:t eq 's365b:{purpose.value}')",
                    "$count": "true",
                    "$select": "id",
                },
                headers={"ConsistencyLevel": "eventual"},
            )
            if apps.get("value"):
                existing.append(purpose)

    licences = []
    for sku in skus:
        used = int(sku.get("consumedUnits") or 0)
        if used <= 0 or sku.get("capabilityStatus", "Enabled") != "Enabled":
            continue
        exchange, files = _workloads(sku.get("servicePlans") or [])
        licences.append(
            Licence(
                sku=str(sku.get("skuPartNumber", "")), in_use=used, exchange=exchange, files=files
            )
        )
    licences.sort(key=lambda lic: -lic.in_use)

    domains = sorted(
        org.get("verifiedDomains") or [], key=lambda d: (not d.get("isDefault"), d.get("name", ""))
    )
    suggested = ["entra"]
    if any(lic.exchange for lic in licences):
        suggested.append("exchange")
    if any(lic.files for lic in licences):
        suggested.append("onedrive")
    found = Discovery(
        tenant_id=str(org.get("id", "")),
        organization=str(org.get("displayName", "")),
        domains=[str(d.get("name", "")) for d in domains],
        admin_name=str(me.get("displayName") or ""),
        admin_upn=str(me.get("userPrincipalName") or ""),
        admin_email=str(me.get("mail") or ""),
        licences=licences,
        existing_apps=existing,
        suggested_modules=[m for m in suggested if m in services.registry],
    )

    choices = await load(services)
    choices.discovery = found
    if choices.modules is None:
        # Keep what already runs (Apply switches unticked modules off); on a
        # new install, start from what the licences suggest.
        async with services.db.session() as s:
            enabled = set(
                (
                    await s.execute(select(ModuleState.module_id).where(ModuleState.enabled))
                ).scalars()
            )
        running = [m for m in services.registry.ids() if m in enabled]
        choices.modules = running or found.suggested_modules
    if not choices.recipients and found.admin_email:
        choices.recipients = [found.admin_email]
    await save(services, choices)
    return found


async def search_people(services: Services, query: str) -> list[Person]:
    """Find people in the tenant by the start of their name or email address.

    Args:
        services: Process services.
        query: What the admin typed (at least 2 characters).

    Returns:
        Up to 10 matches, as Operators until the admin picks a role.

    Raises:
        connect.SessionEndedError: If the sign-in session is over.
    """
    text = query.strip().replace('"', "")
    if len(text) < 2:
        return []
    token = await connect.session_token(services)
    async with GraphClient(StaticToken(token)) as graph:
        found = await graph.get_json(
            "users",
            params={
                "$search": f'"displayName:{text}" OR "mail:{text}" OR "userPrincipalName:{text}"',
                "$select": "id,displayName,userPrincipalName,mail",
                "$top": "10",
                "$count": "true",
            },
            headers={"ConsistencyLevel": "eventual"},
        )
    return [
        Person(
            id=str(u["id"]),
            name=str(u.get("displayName") or ""),
            upn=str(u.get("userPrincipalName") or ""),
            email=str(u.get("mail") or ""),
        )
        for u in found.get("value", [])
    ]


async def chosen_configs(services: Services, choices: WizardChoices) -> dict[str, object]:
    """The configs the chosen modules will run with: as stored, or defaults.

    Args:
        services: Process services.
        choices: The admin's choices.

    Returns:
        Parsed config by module ID, for the chosen, installed modules.
    """
    async with services.db.session() as s:
        stored = {
            st.module_id: st.config for st in (await s.execute(select(ModuleState))).scalars()
        }
    return {
        m: services.registry.parse_config(m, stored.get(m))
        for m in choices.modules or []
        if m in services.registry
    }


async def enable_chosen_modules(services: Services, actor: str) -> None:
    """Switch the chosen modules on and the others off, keeping their settings.

    Does nothing until the admin has chosen. Runs just before Apply, so the
    permissions granted are those of the chosen modules.

    Args:
        services: Process services.
        actor: Username, for the audit log.
    """
    choices = await load(services)
    if choices.modules is None:
        return
    configs = await chosen_configs(services, choices)
    async with services.db.session() as s:
        stored = {st.module_id: st for st in (await s.execute(select(ModuleState))).scalars()}
        for module_id in services.registry.ids():
            enabled = module_id in configs
            current = stored.get(module_id)
            if current is not None and current.enabled == enabled:
                continue
            if current is None and not enabled:
                continue
            config = (
                configs[module_id]
                if enabled
                else services.registry.parse_config(module_id, current.config if current else None)
            ).model_dump(mode="json")  # type: ignore[attr-defined]
            await s.execute(
                insert(ModuleState)
                .values(module_id=module_id, enabled=enabled, config=config)
                .on_conflict_do_update(
                    index_elements=["module_id"], set_={"enabled": enabled, "config": config}
                )
            )
            await audit(
                s,
                actor,
                "module.update",
                target=module_id,
                details={"enabled": enabled, "config": config, "via": "setup wizard"},
            )
