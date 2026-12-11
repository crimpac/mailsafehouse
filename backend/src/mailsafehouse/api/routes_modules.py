"""Module listing, enable/disable and settings."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, ValidationError
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from mailsafehouse.api.deps import AdminDep, ServicesDep, ViewerDep, client_ip
from mailsafehouse.core.audit import audit
from mailsafehouse.db.models import ModuleState, ProtectedObjectRow
from mailsafehouse.graph.client import GraphError
from mailsafehouse.jobs.runner import JobSetupError, discover_objects
from mailsafehouse.modules.sdk import ModuleError

router = APIRouter(prefix="/api/v1", tags=["modules"])


class ColumnOut(BaseModel):
    """A metadata column in the browse view (see :class:`~mailsafehouse.modules.sdk.Column`)."""

    key: str
    label: str
    format: str


class ItemTypeOut(BaseModel):
    """An item type, for labels and columns in the browse view."""

    id: str
    label: str
    icon: str
    columns: list[ColumnOut]
    preview: bool
    media_type: str
    extension: str
    exports: list[str]


class ModuleOut(BaseModel):
    """A module as shown in the UI."""

    id: str
    display_name: str
    description: str
    version: str
    enabled: bool
    config: dict[str, Any]
    config_schema: dict[str, Any]
    backup_permissions: list[str]
    restore_permissions: list[str]
    export_formats: list[str]
    item_types: list[ItemTypeOut]
    object_noun: list[str]
    restore: bool = False


class ModuleUpdate(BaseModel):
    """Change a module's state. Omitted fields are left unchanged."""

    enabled: bool | None = None
    config: dict[str, Any] | None = None


class PermissionsOut(BaseModel):
    """Graph permissions needed by the enabled modules, with the reason."""

    backup: dict[str, list[str]]
    restore: dict[str, list[str]]


async def _states(services: ServicesDep) -> dict[str, ModuleState]:
    async with services.db.session() as s:
        return {m.module_id: m for m in (await s.execute(select(ModuleState))).scalars()}


def _out(services: ServicesDep, module_id: str, state: ModuleState | None) -> ModuleOut:
    reg = services.registry
    module = reg.get(module_id)
    info = reg.info(module_id)
    config = reg.parse_config(module_id, state.config if state else None)
    return ModuleOut(
        id=info.id,
        display_name=info.display_name,
        description=info.description,
        version=info.version,
        enabled=bool(state and state.enabled),
        config=config.model_dump(mode="json"),
        config_schema=type(config).model_json_schema(),
        backup_permissions=sorted(module.required_permissions(config, restore=False)),
        restore_permissions=sorted(module.required_permissions(config, restore=True)),
        export_formats=module.export_formats(),
        object_noun=list(module.object_noun),
        restore=module.supports_restore(),
        item_types=[
            ItemTypeOut(
                id=t.id,
                label=t.label,
                icon=t.icon,
                columns=[
                    ColumnOut(key=c, label=c, format="text")
                    if isinstance(c, str)
                    else ColumnOut(key=c.key, label=c.label, format=c.format)
                    for c in t.columns
                ],
                preview=t.preview,
                media_type=t.media_type,
                extension=t.extension,
                exports=list(t.exports),
            )
            for t in module.item_types()
        ],
    )


@router.get("/modules", response_model=list[ModuleOut])
async def list_modules(services: ServicesDep, _: ViewerDep) -> list[ModuleOut]:
    """List installed modules with their state, settings and permissions."""
    states = await _states(services)
    return [_out(services, mid, states.get(mid)) for mid in services.registry.ids()]


@router.put("/modules/{module_id}", response_model=ModuleOut)
async def update_module(
    module_id: str, body: ModuleUpdate, request: Request, services: ServicesDep, actor: AdminDep
) -> ModuleOut:
    """Enable or disable a module, or change its settings.

    Disabling a module stops new backups; existing backups stay browsable.
    """
    if module_id not in services.registry:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"module {module_id!r} is not installed")
    states = await _states(services)
    current = states.get(module_id)
    enabled = body.enabled if body.enabled is not None else bool(current and current.enabled)
    raw_config = body.config if body.config is not None else (current.config if current else {})
    try:
        config = services.registry.parse_config(module_id, raw_config).model_dump(mode="json")
    except ValidationError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, exc.errors()) from exc

    async with services.db.session() as s:
        await s.execute(
            insert(ModuleState)
            .values(module_id=module_id, enabled=enabled, config=config)
            .on_conflict_do_update(
                index_elements=["module_id"], set_={"enabled": enabled, "config": config}
            )
        )
        await audit(
            s,
            actor.username,
            "module.update",
            target=module_id,
            details={"enabled": enabled, "config": config},
            ip=client_ip(request),
        )
    return _out(services, module_id, (await _states(services)).get(module_id))


@router.get("/permissions", response_model=PermissionsOut)
async def required_permissions(services: ServicesDep, _: ViewerDep) -> PermissionsOut:
    """Return the Graph permissions the enabled modules need, and which module needs each."""
    states = await _states(services)
    enabled = {
        mid: services.registry.parse_config(mid, st.config)
        for mid, st in states.items()
        if st.enabled and mid in services.registry
    }

    def fmt(perms: dict[str, set[str]]) -> dict[str, list[str]]:
        """Sort permissions and module IDs for stable output."""
        return {p: sorted(m) for p, m in sorted(perms.items())}

    return PermissionsOut(
        backup=fmt(services.registry.required_permissions(enabled, restore=False)),
        restore=fmt(services.registry.required_permissions(enabled, restore=True)),
    )


class ObjectOut(BaseModel):
    """Something a module can protect (a mailbox, a category…)."""

    external_id: str
    display_name: str
    kind: str
    metadata: dict[str, Any]
    last_seen_at: datetime


class ObjectsOut(BaseModel):
    """A module's protected objects, as last discovered."""

    objects: list[ObjectOut]
    discovered_at: datetime | None


@router.get("/modules/{module_id}/objects", response_model=ObjectsOut)
async def module_objects(
    module_id: str, services: ServicesDep, _: ViewerDep, refresh: bool = False
) -> ObjectsOut:
    """List what a module can back up, for choosing what a job includes.

    With ``refresh`` the module discovers objects in the tenant now (a few
    Graph requests); otherwise the list from the last discovery is returned.
    """
    if module_id not in services.registry:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"module {module_id!r} is not installed")
    if refresh:
        try:
            await discover_objects(services, module_id)
        except JobSetupError as exc:
            raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
        except ModuleError as exc:
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc
        except GraphError as exc:
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"Microsoft Graph: {exc}") from exc
    async with services.db.session() as s:
        rows = (
            (
                await s.execute(
                    select(ProtectedObjectRow)
                    .where(
                        ProtectedObjectRow.module_id == module_id,
                        ProtectedObjectRow.gone_at.is_(None),
                    )
                    .order_by(ProtectedObjectRow.display_name)
                )
            )
            .scalars()
            .all()
        )
    return ObjectsOut(
        objects=[
            ObjectOut(
                external_id=r.external_id,
                display_name=r.display_name,
                kind=r.kind,
                metadata=dict(r.meta),
                last_seen_at=r.last_seen_at,
            )
            for r in rows
        ],
        discovered_at=max((r.last_seen_at for r in rows), default=None),
    )
