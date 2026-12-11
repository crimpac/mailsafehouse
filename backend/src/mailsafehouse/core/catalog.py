"""Catalog writes: protected objects, item versions and sync state.

The catalog is the database record of what was backed up and when. Content
itself lives in the repository; versions store a
:class:`~mailsafehouse.storage.repository.ContentRef` pointing to it.

Versioning rules (see :meth:`Catalog.record`):

* A new item gets its first version.
* A changed item closes its current version (``valid_to = now``) and gets a
  new one.
* An unchanged item (same content, name, path and metadata) gets nothing, so
  re-reading the same data after a crash or a full resync costs no space.
* A deleted item closes its current version and gets a deletion marker.
* An item whose current version is in another repository gets a new
  version in this one, even if unchanged: after a job moves to a new
  repository, that repository alone holds every current item.

Sync state is saved with the repository it was saved for. A backup into
another repository starts from what
:meth:`~mailsafehouse.modules.sdk.BackupModule.state_for_new_repository` keeps.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import func, select, true, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from mailsafehouse.db.models import Item, ItemVersionRow, ProtectedObjectRow, SyncStateRow
from mailsafehouse.modules.sdk import (
    BackupModule,
    GroupChange,
    ItemVersion,
    ProtectedObject,
    SyncState,
)
from mailsafehouse.storage.repository import ContentRef


@dataclass(slots=True)
class VersionStats:
    """Counts of what :meth:`Catalog.record` did.

    Attributes:
        new: Items seen for the first time.
        changed: Items with a new version.
        unchanged: Items that matched their current version.
        deleted: Items marked deleted.
        bytes: Plaintext bytes of content in new versions.
    """

    new: int = 0
    changed: int = 0
    unchanged: int = 0
    deleted: int = 0
    bytes: int = 0

    def add(self, other: VersionStats) -> None:
        """Add another set of counts to this one.

        Args:
            other: Counts to add.
        """
        self.new += other.new
        self.changed += other.changed
        self.unchanged += other.unchanged
        self.deleted += other.deleted
        self.bytes += other.bytes

    def as_dict(self) -> dict[str, int]:
        """Return the counts as a dict (for ``job_run.stats``).

        Returns:
            The counts.
        """
        return {
            "new": self.new,
            "changed": self.changed,
            "unchanged": self.unchanged,
            "deleted": self.deleted,
            "bytes": self.bytes,
        }


class Catalog:
    """Catalog operations within one database session.

    Args:
        session: Open session; the caller commits.
    """

    def __init__(self, session: AsyncSession) -> None:
        self.s = session

    async def sync_objects(
        self, tenant_fk: int, module_id: str, objects: Iterable[ProtectedObject], now: datetime
    ) -> list[ProtectedObjectRow]:
        """Upsert discovered objects and mark undiscovered ones as gone.

        Args:
            tenant_fk: Tenant row ID.
            module_id: Module that discovered the objects.
            objects: Everything the module discovered this time.
            now: Discovery time.

        Returns:
            Rows for the discovered objects.
        """
        rows: list[ProtectedObjectRow] = []
        seen: set[int] = set()
        for obj in objects:
            stmt = (
                insert(ProtectedObjectRow)
                .values(
                    tenant_fk=tenant_fk,
                    module_id=module_id,
                    kind=obj.kind,
                    external_id=obj.external_id,
                    display_name=obj.display_name,
                    meta=obj.metadata,
                    first_seen_at=now,
                    last_seen_at=now,
                )
                .on_conflict_do_update(
                    constraint="uq_protected_object_tenant_fk",
                    set_={
                        "display_name": obj.display_name,
                        "metadata": obj.metadata,
                        "last_seen_at": now,
                        "gone_at": None,
                    },
                )
                .returning(ProtectedObjectRow)
            )
            row = (await self.s.execute(stmt)).scalar_one()
            rows.append(row)
            seen.add(row.id)
        await self.s.execute(
            update(ProtectedObjectRow)
            .where(
                ProtectedObjectRow.tenant_fk == tenant_fk,
                ProtectedObjectRow.module_id == module_id,
                ProtectedObjectRow.gone_at.is_(None),
                ProtectedObjectRow.id.not_in(seen) if seen else true(),
            )
            .values(gone_at=now)
        )
        return rows

    async def load_state(self, object_fk: int) -> SyncState:
        """Return the last saved sync state of an object.

        Args:
            object_fk: Protected object row ID.

        Returns:
            The state; empty if never saved.
        """
        row = await self.s.get(SyncStateRow, object_fk)
        return SyncState(dict(row.state)) if row else SyncState()

    async def state_for(
        self, object_fk: int, repository_fk: int, module: BackupModule
    ) -> SyncState:
        """Return the state a backup of an object into a repository starts from.

        Args:
            object_fk: Protected object row ID.
            repository_fk: Repository the backup writes to.
            module: The object's module.

        Returns:
            The saved state; if it was saved for another repository, what
            the module keeps of it for a backup into a new one.
        """
        row = await self.s.get(SyncStateRow, object_fk)
        if row is None or not row.state:
            return SyncState()
        state = SyncState(dict(row.state))
        if row.repository_fk == repository_fk:
            return state
        return module.state_for_new_repository(state)

    async def current_items(
        self, object_fk: int, field: str, value: str, repository_fk: int | None = None
    ) -> dict[str, dict[str, Any]]:
        """An object's current, not deleted items with ``meta[field] == value``.

        Args:
            object_fk: Protected object row ID.
            field: Metadata field, e.g. ``"folder_id"``.
            value: Its value.
            repository_fk: If given, items whose current version is in
                another repository come with empty metadata, so a module
                comparing change keys reads them again.

        Returns:
            Their metadata, by item key.
        """
        rows = await self.s.execute(
            select(Item.item_key, ItemVersionRow.meta, ItemVersionRow.repository_fk)
            .join(ItemVersionRow, ItemVersionRow.item_fk == Item.id)
            .where(
                Item.protected_object_fk == object_fk,
                ItemVersionRow.valid_to.is_(None),
                ItemVersionRow.deleted.is_(False),
                ItemVersionRow.meta[field].astext == value,
            )
        )
        return {
            key: dict(meta or {}) if repository_fk in (None, repo) else {}
            for key, meta, repo in rows.all()
        }

    async def state_version(self, object_fk: int) -> str | None:
        """Return the version of the module that last saved an object's state.

        Args:
            object_fk: Protected object row ID.

        Returns:
            The module version; ``None`` if never saved.
        """
        row = await self.s.get(SyncStateRow, object_fk)
        return row.module_version if row else None

    async def save_state(
        self, object_fk: int, state: SyncState, module_version: str, repository_fk: int
    ) -> None:
        """Save an object's sync state.

        Args:
            object_fk: Protected object row ID.
            state: State to save.
            module_version: Version of the module that produced it.
            repository_fk: Repository the backup that produced it writes to.
        """
        values = {
            "state": state.data,
            "module_version": module_version,
            "repository_fk": repository_fk,
        }
        stmt = (
            insert(SyncStateRow)
            .values(protected_object_fk=object_fk, **values)
            .on_conflict_do_update(index_elements=["protected_object_fk"], set_=values)
        )
        await self.s.execute(stmt)

    async def apply_group(
        self,
        object_fk: int,
        change: GroupChange,
        *,
        repository_fk: int,
        run_fk: int | None,
        now: datetime,
    ) -> tuple[VersionStats, list[ItemVersion]]:
        """Re-path or delete every current item of a group.

        Args:
            object_fk: Protected object row ID.
            change: The group change yielded by the module.
            repository_fk: Repository of the new versions (content is
                reused, so this is the current version's repository).
            run_fk: Job run that produced it.
            now: Commit time.

        Returns:
            What changed, and the new versions (without content) for change
            tracking.
        """
        stats = VersionStats()
        rows = (
            await self.s.execute(
                select(ItemVersionRow, Item)
                .join(Item, Item.id == ItemVersionRow.item_fk)
                .where(
                    Item.protected_object_fk == object_fk,
                    ItemVersionRow.valid_to.is_(None),
                    ItemVersionRow.deleted.is_(False),
                    ItemVersionRow.meta[change.key].astext == change.value,
                )
                .with_for_update(of=ItemVersionRow)
            )
        ).all()
        changed: list[ItemVersion] = []
        for current, item in rows:
            if not change.deleted and (change.path is None or change.path == current.path):
                stats.unchanged += 1
                continue
            current.valid_to = now
            new = ItemVersionRow(
                item_fk=item.id,
                run_fk=run_fk,
                repository_fk=current.repository_fk if not change.deleted else repository_fk,
                valid_from=now,
                deleted=change.deleted,
                name=current.name,
                path=current.path if change.path is None else change.path,
                modified_at=current.modified_at,
                size=0 if change.deleted else current.size,
                content=None if change.deleted else current.content,
                meta=current.meta,
            )
            self.s.add(new)
            if change.deleted:
                stats.deleted += 1
            else:
                stats.changed += 1
            changed.append(
                ItemVersion(
                    item_key=item.item_key,
                    item_type=item.item_type,
                    name=new.name,
                    path=new.path,
                    deleted=change.deleted,
                    metadata=dict(new.meta),
                )
            )
        await self.s.flush()
        return stats, changed

    async def record(
        self,
        object_fk: int,
        version: ItemVersion,
        content: ContentRef | None,
        *,
        repository_fk: int,
        run_fk: int | None,
        now: datetime,
    ) -> VersionStats:
        """Record one item version yielded by a module.

        Args:
            object_fk: Protected object row ID.
            version: The module's item version.
            content: Where its content was stored, if it has content.
            repository_fk: Repository holding the content.
            run_fk: Job run that produced it.
            now: Commit time; becomes ``valid_from`` / ``valid_to``.

        Returns:
            What changed (one counter is incremented).
        """
        stats = VersionStats()
        item_stmt = (
            insert(Item)
            .values(
                protected_object_fk=object_fk,
                item_key=version.item_key,
                item_type=version.item_type,
            )
            .on_conflict_do_update(
                constraint="uq_item_protected_object_fk", set_={"item_type": version.item_type}
            )
            .returning(Item.id)
        )
        item_id = (await self.s.execute(item_stmt)).scalar_one()
        current = (
            await self.s.execute(
                select(ItemVersionRow)
                .where(ItemVersionRow.item_fk == item_id, ItemVersionRow.valid_to.is_(None))
                .with_for_update()
            )
        ).scalar_one_or_none()

        content_json = content.to_json() if content else None
        if version.deleted:
            if current is None or current.deleted:
                stats.unchanged += 1
                return stats
            stats.deleted += 1
        elif current is not None and not current.deleted and current.repository_fk != repository_fk:
            # Copied into this repository (see the module doc). Blob IDs
            # differ between repositories, so the content is compared by size.
            if _same(current, version, None, ignore_content=True) and current.size == (
                content.size if content else 0
            ):
                stats.unchanged += 1
            else:
                stats.changed += 1
        elif current is not None and not current.deleted and _same(current, version, content_json):
            stats.unchanged += 1
            return stats
        elif current is None:
            stats.new += 1
        else:
            stats.changed += 1

        if current is not None:
            current.valid_to = now
            if version.deleted:
                # The deletion marker keeps the last known name and place.
                version = ItemVersion(
                    item_key=version.item_key,
                    item_type=version.item_type,
                    name=current.name,
                    path=current.path,
                    modified_at=current.modified_at,
                    deleted=True,
                    metadata=dict(current.meta),
                )
        size = content.size if content else 0
        self.s.add(
            ItemVersionRow(
                item_fk=item_id,
                run_fk=run_fk,
                repository_fk=repository_fk,
                valid_from=now,
                deleted=version.deleted,
                name=version.name,
                path=version.path,
                modified_at=version.modified_at,
                size=0 if version.deleted else size,
                content=None if version.deleted else content_json,
                meta=version.metadata,
            )
        )
        stats.bytes += 0 if version.deleted else size
        await self.s.flush()
        return stats


def _same(
    row: ItemVersionRow,
    version: ItemVersion,
    content: dict[str, Any] | None,
    *,
    ignore_content: bool = False,
) -> bool:
    # Extra copies (e.g. a restore copy) are added later to the current
    # version; only the main content decides whether the item changed.
    main = {k: v for k, v in row.content.items() if k != "extra"} if row.content else None
    return (
        (ignore_content or main == content)
        and row.name == version.name
        and row.path == version.path
        and row.meta == version.metadata
    )


async def refresh_summary(s: AsyncSession, object_fk: int) -> None:
    """Store an object's current item count and newest item time on its row.

    Browse lists thousands of mailboxes; counting their items on every page
    load would read the whole catalog, so the count is kept after each backup.
    """
    current = (
        select(func.count(), func.max(ItemVersionRow.valid_from))
        .join(Item, Item.id == ItemVersionRow.item_fk)
        .where(
            Item.protected_object_fk == object_fk,
            ItemVersionRow.valid_to.is_(None),
            ~ItemVersionRow.deleted,
        )
    )
    n, last = (await s.execute(current)).one()
    await s.execute(
        update(ProtectedObjectRow)
        .where(ProtectedObjectRow.id == object_fk)
        .values(item_count=n, last_backup_at=last)
    )
