"""Browse backups: protected objects, items at a point in time, versions, changes."""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query, Request, status
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import aliased

from mailsafehouse.api.deps import Principal, ServicesDep, ViewerDep, client_ip
from mailsafehouse.core.audit import audit
from mailsafehouse.core.mailview import read_message
from mailsafehouse.core.selection import at_time, escape_like, matches
from mailsafehouse.core.zipstream import zip_stream
from mailsafehouse.db.models import (
    Item,
    ItemVersionRow,
    JobRun,
    ModuleState,
    ProtectedObjectRow,
    RepositoryConfig,
    RunKind,
    RunStatus,
)
from mailsafehouse.jobs.locks import RepositoryBusyError, repository_lock
from mailsafehouse.jobs.restore import RestoreScope, choose, protected_object, stored_item
from mailsafehouse.modules.sdk import ExportFile, ExportRequest, NotSupportedError
from mailsafehouse.storage.repository import ContentRef

router = APIRouter(prefix="/api/v1/browse", tags=["browse"])


# Larger messages are offered as a download only.
MAX_MESSAGE_VIEW = 25 * 1024 * 1024


class ObjectOut(BaseModel):
    """A protected object with its current item count."""

    id: int
    module_id: str
    module_name: str
    kind: str
    external_id: str
    display_name: str
    metadata: dict[str, Any]
    items: int
    last_backup_at: datetime | None
    gone: bool
    hold: bool = False
    hold_reason: str | None = None
    hold_by: str | None = None
    hold_at: datetime | None = None


class SnapshotOut(BaseModel):
    """A point in time that can be browsed: the end of a backup run."""

    run_id: int
    job_id: int | None
    at: datetime
    status: RunStatus


class ItemOut(BaseModel):
    """One item as it was at the requested time."""

    item_id: int
    version_id: int
    item_key: str
    item_type: str
    name: str
    path: str
    metadata: dict[str, Any]
    deleted: bool
    size: int
    valid_from: datetime


class ItemPage(BaseModel):
    """A page of items plus the folders (paths) of the whole object."""

    total: int
    items: list[ItemOut]
    paths: dict[str, int]


class VersionOut(BaseModel):
    """One version of an item."""

    version_id: int
    run_id: int | None
    valid_from: datetime
    valid_to: datetime | None
    deleted: bool
    name: str
    size: int


class ChangeOut(BaseModel):
    """An item that changed between two points in time."""

    change: Literal["new", "changed", "deleted"]
    item_id: int
    item_type: str
    name: str
    path: str
    version_id: int
    previous_version_id: int | None
    at: datetime


def _version(v: ItemVersionRow, item: Item) -> ItemOut:
    return ItemOut(
        item_id=item.id,
        version_id=v.id,
        item_key=item.item_key,
        item_type=item.item_type,
        name=v.name,
        path=v.path,
        metadata=dict(v.meta or {}),
        deleted=v.deleted,
        size=v.size,
        valid_from=v.valid_from,
    )


class ObjectPage(BaseModel):
    """A page of protected objects, and how many match in all."""

    total: int
    objects: list[ObjectOut]


class AreaOut(BaseModel):
    """A module with the number of its protected objects."""

    module_id: str
    module_name: str
    objects: int


def _object_out(o: ProtectedObjectRow, services: Any) -> ObjectOut:
    reg = services.registry
    return ObjectOut(
        id=o.id,
        module_id=o.module_id,
        module_name=reg.get(o.module_id).display_name if o.module_id in reg else o.module_id,
        kind=o.kind,
        external_id=o.external_id,
        display_name=o.display_name,
        metadata=dict(o.meta or {}),
        items=o.item_count,
        last_backup_at=o.last_backup_at,
        gone=o.gone_at is not None,
        hold=o.hold,
        hold_reason=o.hold_reason,
        hold_by=o.hold_by,
        hold_at=o.hold_at,
    )


@router.get("/objects", response_model=ObjectPage)
async def list_objects(
    services: ServicesDep,
    _: ViewerDep,
    q: str = Query("", max_length=200),
    module_id: str | None = None,
    backed_up: bool = False,
    hold: bool | None = None,
    hold_first: bool = False,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> ObjectPage:
    """List protected objects (mailboxes, drives, directory areas…), a page at a time.

    ``q`` matches the name or any metadata value, such as a mailbox's
    address, case-insensitively. ``backed_up`` leaves out objects with no
    items; ``hold`` keeps only objects on (or off) legal hold. Objects are
    ordered by module, then name; ``hold_first`` puts those on hold first.
    """
    stmt = select(ProtectedObjectRow)
    if module_id:
        stmt = stmt.where(ProtectedObjectRow.module_id == module_id)
    if backed_up:
        stmt = stmt.where(ProtectedObjectRow.item_count > 0)
    if hold is not None:
        stmt = stmt.where(ProtectedObjectRow.hold.is_(hold))
    if q.strip():
        pattern = f"%{escape_like(q.strip())}%"
        kv = func.jsonb_each_text(ProtectedObjectRow.meta).table_valued("key", "value").alias("kv")
        in_meta = select(1).select_from(kv).where(kv.c.value.ilike(pattern, escape="\\")).exists()
        stmt = stmt.where(or_(ProtectedObjectRow.display_name.ilike(pattern, escape="\\"), in_meta))
    order = [
        ProtectedObjectRow.module_id,
        func.lower(ProtectedObjectRow.display_name),
        ProtectedObjectRow.id,
    ]
    if hold_first:
        order.insert(0, ProtectedObjectRow.hold.desc())
    async with services.db.session() as s:
        total = (await s.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
        rows = (await s.execute(stmt.order_by(*order).limit(limit).offset(offset))).scalars()
        return ObjectPage(total=total, objects=[_object_out(o, services) for o in rows])


@router.get("/objects/{object_id}", response_model=ObjectOut)
async def get_object(object_id: int, services: ServicesDep, _: ViewerDep) -> ObjectOut:
    """One protected object."""
    async with services.db.session() as s:
        o = await s.get(ProtectedObjectRow, object_id)
        if o is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no such protected object")
        return _object_out(o, services)


@router.get("/areas", response_model=list[AreaOut])
async def list_areas(services: ServicesDep, _: ViewerDep) -> list[AreaOut]:
    """Modules that have protected objects, with how many each has."""
    stmt = (
        select(ProtectedObjectRow.module_id, func.count())
        .group_by(ProtectedObjectRow.module_id)
        .order_by(ProtectedObjectRow.module_id)
    )
    async with services.db.session() as s:
        rows = (await s.execute(stmt)).all()
    reg = services.registry
    return [
        AreaOut(
            module_id=m,
            module_name=reg.get(m).display_name if m in reg else m,
            objects=n,
        )
        for m, n in rows
    ]


@router.get("/snapshots", response_model=list[SnapshotOut])
async def list_snapshots(
    services: ServicesDep, _: ViewerDep, limit: int = Query(100, ge=1, le=1000)
) -> list[SnapshotOut]:
    """List finished backup runs, newest first; each is a point in time to browse."""
    async with services.db.session() as s:
        runs = (
            await s.execute(
                select(JobRun)
                .where(
                    JobRun.kind == RunKind.BACKUP,
                    JobRun.finished_at.is_not(None),
                    JobRun.status.in_([RunStatus.SUCCESS, RunStatus.WARNING]),
                )
                .order_by(JobRun.finished_at.desc())
                .limit(limit)
            )
        ).scalars()
        return [
            SnapshotOut(run_id=r.id, job_id=r.job_fk, at=r.finished_at, status=r.status)
            for r in runs
            if r.finished_at
        ]


@router.get("/objects/{object_id}/items", response_model=ItemPage)
async def list_items(
    object_id: int,
    services: ServicesDep,
    _: ViewerDep,
    at: datetime | None = None,
    q: str = Query("", max_length=200),
    path: str | None = None,
    include_deleted: bool = False,
    sort: str = Query("name", pattern=r"^-?[A-Za-z][A-Za-z0-9_]{0,63}$"),
    limit: int = Query(200, ge=1, le=1000),
    offset: int = Query(0, ge=0),
) -> ItemPage:
    """List an object's items as they were at ``at`` (default: now).

    ``q`` matches the item name or any metadata value (e.g. the sender),
    case-insensitively; ``path`` limits the list to one folder. ``sort`` is
    ``name``, ``date`` (each item's own date column, such as received for
    mail and start for events, else when it was last modified) or a metadata
    key, such as ``received``; a leading ``-`` sorts newest or largest first.
    Items without the key come last.
    """
    at = at or datetime.now(UTC)
    base = (
        select(ItemVersionRow, Item)
        .join(Item, Item.id == ItemVersionRow.item_fk)
        .where(Item.protected_object_fk == object_id, at_time(at))
    )
    if not include_deleted:
        base = base.where(~ItemVersionRow.deleted)
    paths_stmt = (
        select(ItemVersionRow.path, func.count())
        .join(Item, Item.id == ItemVersionRow.item_fk)
        .where(Item.protected_object_fk == object_id, at_time(at))
        .group_by(ItemVersionRow.path)
    )
    if not include_deleted:
        paths_stmt = paths_stmt.where(~ItemVersionRow.deleted)
    if q:
        base = base.where(matches(q))
    if path is not None:
        base = base.where(ItemVersionRow.path == path)
    async with services.db.session() as s:
        obj = await s.get(ProtectedObjectRow, object_id)
        if obj is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no such protected object")
        reg = services.registry
        dates = (
            [
                c.key
                for t in reg.get(obj.module_id).item_types()
                for c in t.columns
                if c.format == "datetime"
            ]
            if obj.module_id in reg
            else []
        )
        total = (await s.execute(select(func.count()).select_from(base.subquery()))).scalar_one()
        order = _order(sort, dates)
        rows = (await s.execute(base.order_by(*order, Item.id).limit(limit).offset(offset))).all()
        paths = {p: n for p, n in (await s.execute(paths_stmt)).all()}
    return ItemPage(total=total, items=[_version(v, i) for v, i in rows], paths=paths)


def _order(sort: str, dates: list[str]) -> list[Any]:
    """ORDER BY terms for :func:`list_items`'s ``sort``.

    ``dates`` are the module's date columns, for ``date``. Their values are
    ISO 8601 text (a date, or a UTC time ending in ``Z``), so they sort as
    text, mixed with the modification time written the same way.
    """
    desc = sort.startswith("-")
    key = sort.removeprefix("-")
    name = func.lower(ItemVersionRow.name)
    if key == "name":
        return [name.desc() if desc else name]
    if key == "date":
        modified = func.to_char(
            func.timezone("UTC", ItemVersionRow.modified_at), 'YYYY-MM-DD"T"HH24:MI:SS"Z"'
        )
        value = func.coalesce(*(ItemVersionRow.meta[k].astext for k in dates), modified)
    else:
        value = ItemVersionRow.meta[key].astext
    return [(value.desc() if desc else value.asc()).nulls_last(), name]


@router.get("/items/{item_id}/versions", response_model=list[VersionOut])
async def item_versions(item_id: int, services: ServicesDep, _: ViewerDep) -> list[VersionOut]:
    """List every stored version of an item, newest first."""
    async with services.db.session() as s:
        rows = (
            await s.execute(
                select(ItemVersionRow)
                .where(ItemVersionRow.item_fk == item_id)
                .order_by(ItemVersionRow.valid_from.desc())
            )
        ).scalars()
        out = [
            VersionOut(
                version_id=v.id,
                run_id=v.run_fk,
                valid_from=v.valid_from,
                valid_to=v.valid_to,
                deleted=v.deleted,
                name=v.name,
                size=v.size,
            )
            for v in rows
        ]
    if not out:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such item")
    return out


async def _open_content(
    version_id: int, request: Request, services: ServicesDep, principal: Principal, action: str
) -> tuple[ContentRef, Any]:
    """Find a version's content and audit the access.

    Returns:
        The content reference and the open repository holding it.
    """
    async with services.db.session() as s:
        row = (
            await s.execute(
                select(ItemVersionRow, Item, RepositoryConfig)
                .join(Item, Item.id == ItemVersionRow.item_fk)
                .join(RepositoryConfig, RepositoryConfig.id == ItemVersionRow.repository_fk)
                .where(ItemVersionRow.id == version_id)
            )
        ).first()
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no such version")
        version, item, repo_row = row
        if version.content is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "this version has no content")
        await audit(
            s,
            principal.username,
            action,
            target=f"{item.item_type}:{item.item_key}",
            details={"version_id": version_id, "name": version.name},
            ip=client_ip(request),
        )
    ref = ContentRef.from_json(dict(version.content))
    return ref, await services.open_repository(repo_row)


@router.get("/versions/{version_id}/content")
async def version_content(
    version_id: int, request: Request, services: ServicesDep, principal: ViewerDep
) -> StreamingResponse:
    """Return the stored content of one version (audited)."""
    ref, repo = await _open_content(version_id, request, services, principal, "browse.content")

    async def body() -> AsyncIterator[bytes]:
        """Stream the content from the repository."""
        async for piece in repo.get_content(ref):
            yield piece

    return StreamingResponse(
        body(),
        media_type="application/octet-stream",
        headers={
            "Content-Length": str(ref.size),
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": "attachment",
        },
    )


@router.get("/objects/{object_id}/changes", response_model=list[ChangeOut])
async def list_changes(
    object_id: int,
    services: ServicesDep,
    _: ViewerDep,
    since: datetime,
    until: datetime | None = None,
    limit: int = Query(1000, ge=1, le=5000),
) -> list[ChangeOut]:
    """List items that were added, changed or deleted after ``since`` up to ``until``.

    Each item appears once, with its latest version in the window and the
    version that was current at ``since`` (for a diff).
    """
    until = until or datetime.now(UTC)
    before = aliased(ItemVersionRow)
    latest = (
        select(
            ItemVersionRow.item_fk.label("item_fk"),
            func.max(ItemVersionRow.valid_from).label("vf"),
        )
        .join(Item, Item.id == ItemVersionRow.item_fk)
        .where(
            Item.protected_object_fk == object_id,
            ItemVersionRow.valid_from > since,
            ItemVersionRow.valid_from <= until,
        )
        .group_by(ItemVersionRow.item_fk)
        .subquery()
    )
    stmt = (
        select(ItemVersionRow, Item, before)
        .join(
            latest,
            and_(
                latest.c.item_fk == ItemVersionRow.item_fk,
                latest.c.vf == ItemVersionRow.valid_from,
            ),
        )
        .join(Item, Item.id == ItemVersionRow.item_fk)
        .outerjoin(
            before,
            and_(
                before.item_fk == ItemVersionRow.item_fk,
                before.valid_from <= since,
                or_(before.valid_to.is_(None), before.valid_to > since),
            ),
        )
        .order_by(ItemVersionRow.path, func.lower(ItemVersionRow.name))
        .limit(limit)
    )
    out: list[ChangeOut] = []
    async with services.db.session() as s:
        for v, item, prev in (await s.execute(stmt)).all():
            existed = prev is not None and not prev.deleted
            if v.deleted and not existed:
                continue  # appeared and vanished inside the window
            if not v.deleted and existed and prev.content == v.content and prev.meta == v.meta:
                continue  # changed and changed back
            kind: Literal["new", "changed", "deleted"] = (
                "deleted" if v.deleted else "changed" if existed else "new"
            )
            out.append(
                ChangeOut(
                    change=kind,
                    item_id=item.id,
                    item_type=item.item_type,
                    name=prev.name if v.deleted and prev else v.name,
                    path=prev.path if v.deleted and prev else v.path,
                    version_id=v.id,
                    previous_version_id=prev.id if existed and prev else None,
                    at=v.valid_from,
                )
            )
    return out


class AttachmentOut(BaseModel):
    """An attachment of a backed-up email."""

    filename: str
    content_type: str
    size: int


class MessageOut(BaseModel):
    """A backed-up email, prepared for reading in the browser."""

    subject: str
    sender: str
    to: str
    cc: str
    date: str
    body: str
    body_was_html: bool
    truncated: bool
    attachments: list[AttachmentOut]


@router.get("/versions/{version_id}/message", response_model=MessageOut)
async def version_message(
    version_id: int, request: Request, services: ServicesDep, principal: ViewerDep
) -> MessageOut:
    """Return a stored email as headers, plain text and an attachment list (audited).

    HTML bodies are converted to text on the server, so nothing from the
    message runs or loads in the browser.
    """
    ref, repo = await _open_content(version_id, request, services, principal, "browse.message")
    if ref.size > MAX_MESSAGE_VIEW:
        raise HTTPException(
            status.HTTP_413_CONTENT_TOO_LARGE,
            "this message is too large to show here; download the .eml file instead",
        )
    raw = b"".join([p async for p in repo.get_content(ref)])
    view = read_message(raw)
    return MessageOut(
        subject=view.subject,
        sender=view.sender,
        to=view.to,
        cc=view.cc,
        date=view.date,
        body=view.body,
        body_was_html=view.body_was_html,
        truncated=view.truncated,
        attachments=[AttachmentOut(**a) for a in view.attachments],
    )


class ExportSpec(RestoreScope):
    """Items to download as a portable file (the same choice as a restore)."""

    format: Literal["ics", "vcf", "eml", "zip"]


EXPORT_MAX = 50_000  # items in one download
MEDIA_TYPES = {"ics": "text/calendar; charset=utf-8", "vcf": "text/vcard; charset=utf-8"}
# Formats with a file per item, downloaded as a ZIP archive.
ARCHIVED = {"eml", "zip"}


@router.post("/export")
async def export_items(
    spec: ExportSpec, request: Request, services: ServicesDep, principal: ViewerDep
) -> Response:
    """Download backed-up items in a portable format (audited).

    The items are chosen like a restore's: picked ones, or a folder, a
    search, as of a point in time. Only item types offering the format are
    included (e.g. events and tasks for ``ics``, contacts for ``vcf``).
    Messages (``eml``) and files (``zip``) come as a ZIP archive of one
    file each, in their folders, streamed as it is written.
    """
    at = spec.at or datetime.now(UTC)
    reg = services.registry
    async with services.db.session() as s:
        obj = await s.get(ProtectedObjectRow, spec.object_id)
        if obj is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no such protected object")
        if obj.module_id not in reg:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "the module is not installed")
        module = reg.get(obj.module_id)
        offering = {t.id for t in module.item_types() if spec.format in t.exports}
        chosen = await choose(s, spec, at, item_types=offering, limit=EXPORT_MAX + 1)
        if not chosen:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "nothing to export here")
        if len(chosen) > EXPORT_MAX:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, f"too many items for one download (over {EXPORT_MAX})"
            )
        state = await s.get(ModuleState, obj.module_id)
        repo_rows = {
            r.id: r
            for r in (
                await s.execute(
                    select(RepositoryConfig).where(
                        RepositoryConfig.id.in_({c.version.repository_fk for c in chosen})
                    )
                )
            ).scalars()
        }
        await audit(
            s,
            principal.username,
            "browse.export",
            target=f"{obj.module_id}:{obj.external_id}",
            details={"format": spec.format, "items": len(chosen), "path": spec.path},
            ip=client_ip(request),
        )
    config = reg.parse_config(obj.module_id, dict(state.config) if state else None)
    name = spec.path.rsplit("/", 1)[-1] if spec.path else None
    if len(chosen) == 1:
        name = chosen[0].version.name
    files: list[ExportFile] = []
    # Held until the files are read: to the end of the stream for an archive.
    locks = contextlib.AsyncExitStack()
    try:
        repos = {}
        for repo_id, repo_row in repo_rows.items():
            # Retention may not reclaim space while this reads.
            await locks.enter_async_context(
                repository_lock(services.db, repo_id, exclusive=False, wait=False)
            )
            repos[repo_id] = await services.open_repository(repo_row)
        source = protected_object(obj)
        items = [stored_item(c, source, repos[c.version.repository_fk]) for c in chosen]
        request_ = ExportRequest(items, spec.format, {"name": name})
        files = [f async for f in module.export(config, request_)]
    except RepositoryBusyError as exc:
        await locks.aclose()
        raise HTTPException(
            status.HTTP_409_CONFLICT, "retention is tidying the backup storage; try again shortly"
        ) from exc
    except NotSupportedError as exc:
        await locks.aclose()
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    except BaseException:
        await locks.aclose()
        raise
    if spec.format in ARCHIVED and files:

        async def archive() -> AsyncIterator[bytes]:
            """The archive, then the repositories' locks are released."""
            try:
                async for piece in zip_stream(files, datetime.now(UTC)):
                    yield piece
            finally:
                await locks.aclose()

        return StreamingResponse(
            archive(),
            media_type="application/zip",
            headers={
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Content-Disposition": _attachment(f"{name or obj.display_name}.zip"),
            },
        )
    await locks.aclose()
    if len(files) != 1 or not isinstance(files[0].content, bytes):
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "the export produced no file")
    return Response(
        files[0].content,
        media_type=MEDIA_TYPES[spec.format],
        headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": _attachment(files[0].path),
        },
    )


def _attachment(filename: str) -> str:
    """A ``Content-Disposition`` header naming the file (RFC 6266, any language)."""
    safe = "".join(c if c.isascii() and (c.isalnum() or c in " ._-()") else "_" for c in filename)
    return (
        f"attachment; filename=\"{safe.strip() or 'export'}\"; filename*=UTF-8''{quote(filename)}"
    )
