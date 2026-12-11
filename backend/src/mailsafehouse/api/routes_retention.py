"""Retention policies, holds and housekeeping settings."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import procrastinate.exceptions
from fastapi import APIRouter, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from mailsafehouse.api.deps import AdminDep, ServicesDep, ViewerDep, client_ip
from mailsafehouse.core import settings_store
from mailsafehouse.core.audit import audit
from mailsafehouse.db.models import ProtectedObjectRow, RepositoryConfig
from mailsafehouse.jobs.retention import HousekeepingSettings, keep_days, preview

router = APIRouter(prefix="/api/v1", tags=["retention"])

MAX_DAYS = 36500


class PreviewOut(BaseModel):
    """What a retention policy would remove if it ran now."""

    keep_days: int | None
    versions: int
    items: int
    size: int
    held_objects: int
    cutoff: datetime | None


class RetentionIn(BaseModel):
    """A repository's retention policy."""

    keep_days: int | None = Field(
        None, ge=1, le=MAX_DAYS, description="Keep restore points this many days; null = forever"
    )
    confirm: bool = Field(
        False,
        description="Required when the period gets shorter: older backups will be deleted",
    )


def shortens(before: int | None, after: int | None) -> bool:
    """Whether a new retention period deletes backups the old one kept.

    Args:
        before: Current period in days (``None`` = forever).
        after: New period.

    Returns:
        True if the new period is shorter.
    """
    return after is not None and (before is None or after < before)


class RetentionOut(PreviewOut):
    """The saved policy, with what its next run will remove."""


async def _repo(s: AsyncSession, repository_id: int) -> RepositoryConfig:
    repo = await s.get(RepositoryConfig, repository_id)
    if repo is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such repository")
    return repo


def _out(days: int | None, p: Any) -> dict[str, Any]:
    return {
        "keep_days": days,
        "versions": p.versions,
        "items": p.items,
        "size": p.size,
        "held_objects": p.held_objects,
        "cutoff": p.cutoff,
    }


@router.get("/repositories/{repository_id}/retention/preview", response_model=PreviewOut)
async def retention_preview(
    repository_id: int,
    services: ServicesDep,
    _: ViewerDep,
    keep_days_param: int | None = Query(None, alias="keep_days", ge=1, le=MAX_DAYS),
) -> PreviewOut:
    """Count what a retention period would remove now (nothing is changed)."""
    async with services.db.session() as s:
        await _repo(s, repository_id)
        return PreviewOut(**_out(keep_days_param, await preview(s, repository_id, keep_days_param)))


@router.get("/repositories/{repository_id}/retention", response_model=RetentionOut)
async def get_retention(repository_id: int, services: ServicesDep, _: ViewerDep) -> RetentionOut:
    """The repository's policy and what its next run would remove."""
    async with services.db.session() as s:
        days = keep_days(await _repo(s, repository_id))
        return RetentionOut(**_out(days, await preview(s, repository_id, days)))


@router.put("/repositories/{repository_id}/retention", response_model=RetentionOut)
async def set_retention(
    repository_id: int,
    body: RetentionIn,
    request: Request,
    services: ServicesDep,
    actor: AdminDep,
) -> RetentionOut:
    """Set the retention period. Data is removed at the next retention run."""
    async with services.db.session() as s:
        repo = await _repo(s, repository_id)
        before = keep_days(repo)
        if shortens(before, body.keep_days) and not body.confirm:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "A shorter retention period deletes older backups permanently: confirm it.",
            )
        repo.retention = {"keep_days": body.keep_days} if body.keep_days else {}
        p = await preview(s, repository_id, body.keep_days)
        await audit(
            s,
            actor.username,
            "retention.policy",
            target=repo.name,
            details={"from": before, "to": body.keep_days, "would_remove_versions": p.versions},
            ip=client_ip(request),
        )
        return RetentionOut(**_out(body.keep_days, p))


@router.post("/repositories/{repository_id}/retention/run", status_code=status.HTTP_202_ACCEPTED)
async def run_retention_now(
    repository_id: int, request: Request, services: ServicesDep, actor: AdminDep
) -> dict[str, str]:
    """Queue a retention run for the repository now."""
    async with services.db.session() as s:
        repo = await _repo(s, repository_id)
        try:
            await services.enqueue_retention(repository_id, actor.username)
        except procrastinate.exceptions.AlreadyEnqueued as exc:
            raise HTTPException(status.HTTP_409_CONFLICT, "retention is already queued") from exc
        await audit(s, actor.username, "retention.queue", target=repo.name, ip=client_ip(request))
    return {"status": "queued"}


class HoldIn(BaseModel):
    """Place or release a hold."""

    hold: bool
    reason: str = Field("", max_length=500)


class HoldOut(BaseModel):
    """A protected object's hold."""

    id: int
    display_name: str
    hold: bool
    hold_reason: str | None
    hold_by: str | None
    hold_at: datetime | None


@router.put("/objects/{object_id}/hold", response_model=HoldOut)
async def set_hold(
    object_id: int, body: HoldIn, request: Request, services: ServicesDep, actor: AdminDep
) -> HoldOut:
    """Place or release a hold: retention never removes backups of held objects."""
    async with services.db.session() as s:
        obj = await s.get(ProtectedObjectRow, object_id)
        if obj is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no such object")
        if body.hold and not body.reason.strip():
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "give a reason for the hold")
        obj.hold = body.hold
        obj.hold_reason = body.reason.strip() if body.hold else None
        obj.hold_by = actor.username if body.hold else None
        obj.hold_at = datetime.now(UTC) if body.hold else None
        await audit(
            s,
            actor.username,
            "retention.hold" if body.hold else "retention.release",
            target=f"{obj.module_id}:{obj.display_name}",
            details={"reason": body.reason.strip()},
            ip=client_ip(request),
        )
        return HoldOut(
            id=obj.id,
            display_name=obj.display_name,
            hold=obj.hold,
            hold_reason=obj.hold_reason,
            hold_by=obj.hold_by,
            hold_at=obj.hold_at,
        )


@router.get("/settings/housekeeping", response_model=HousekeepingSettings)
async def get_housekeeping(services: ServicesDep, _: AdminDep) -> HousekeepingSettings:
    """How long audit logs and alerts are kept; when retention runs."""
    async with services.db.session() as s:
        return await settings_store.load(s, HousekeepingSettings)


@router.put("/settings/housekeeping", response_model=HousekeepingSettings)
async def put_housekeeping(
    body: HousekeepingSettings, request: Request, services: ServicesDep, actor: AdminDep
) -> HousekeepingSettings:
    """Change housekeeping settings."""
    async with services.db.session() as s:
        await settings_store.save(s, body)
        await audit(
            s,
            actor.username,
            "settings.housekeeping",
            details=body.model_dump(),
            ip=client_ip(request),
        )
    return body
