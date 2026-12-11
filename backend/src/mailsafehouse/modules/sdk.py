"""The module contract: what every backup module implements.

The core calls modules only through :class:`BackupModule`. A module never
opens database connections or storage handles itself; everything it may use
is passed in a :class:`ModuleContext`.

Backup flow, from a module's point of view:

1. :meth:`BackupModule.discover` lists what can be protected
   (:class:`ProtectedObject`: a mailbox, a drive, the tenant directory…).
2. For each selected object the core calls :meth:`BackupModule.backup` with
   the object's saved :class:`SyncState`. The module yields
   :class:`ItemVersion` records for new, changed and deleted items,
   :class:`GroupChange` records for renamed or removed containers, and
   :class:`Checkpoint` markers.
3. At each :class:`Checkpoint` the core makes everything yielded so far
   durable (repository flush + catalog commit) and saves the checkpoint's
   state. After a crash the next run resumes from the last checkpoint, so a
   module should checkpoint after each folder/page it finishes.
"""

from __future__ import annotations

import abc
import asyncio
import enum
import re
from collections.abc import AsyncIterable, AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any, ClassVar, Literal

from pydantic import BaseModel

if TYPE_CHECKING:
    from mailsafehouse.graph.client import GraphClient

MODULE_ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,31}$")


class ModuleError(Exception):
    """Base class for errors raised by modules."""


class NotSupportedError(ModuleError):
    """Raised when a module does not support an operation (e.g. restore)."""


class Severity(enum.StrEnum):
    """Severity of a notification event."""

    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


class EmptyConfig(BaseModel):
    """Config model for modules without settings."""


@dataclass(frozen=True, slots=True)
class ProtectedObject:
    """Something a module can back up as a unit.

    Attributes:
        kind: Object type within the module, e.g. ``"mailbox"`` or ``"site"``.
        external_id: Stable Microsoft 365 ID (user ID, site ID, …).
        display_name: Name shown in the UI.
        metadata: Extra details for selection rules and the UI, such as
            ``{"upn": "...", "groups": [...]}``.
    """

    kind: str
    external_id: str
    display_name: str
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class SyncState:
    """Per-object state a module keeps between runs (e.g. delta links).

    The content of :attr:`data` is private to the module and must be
    JSON-serialisable.

    Attributes:
        data: Module-defined state.
    """

    data: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ItemVersion:
    """One new, changed or deleted item, yielded by :meth:`BackupModule.backup`.

    Attributes:
        item_key: Stable ID of the item within its protected object (e.g. a
            message ID). Versions of the same item share the key.
        item_type: Item type, one of the module's :meth:`BackupModule.item_types`.
        name: Display name (subject, file name, object name).
        path: Location within the object for browsing, e.g.
            ``"Inbox/Projects"``; empty for flat items.
        modified_at: When the item last changed in Microsoft 365.
        deleted: True if the item was deleted since the last run. Deleted
            items carry no content.
        metadata: Searchable/displayable fields (from, to, size, …).
        content: Item content: bytes, or an async iterable of byte pieces for
            large content that should be streamed. ``None`` for metadata-only
            items.
    """

    item_key: str
    item_type: str
    name: str
    path: str = ""
    modified_at: datetime | None = None
    deleted: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)
    content: bytes | AsyncIterable[bytes] | None = None


@dataclass(frozen=True, slots=True)
class GroupChange:
    """A change to every current item in a group, such as a mail folder.

    For when a container is renamed, moved or removed and the module cannot
    list the items that were in it. It applies to every current
    (not deleted) item of the protected object whose ``metadata[key]``
    equals ``value``: each gets a new version with the new path (same
    content), or a deletion marker.

    Attributes:
        key: Metadata key identifying the group, e.g. ``"folder_id"``.
        value: The group's value of that key.
        path: New path for the items; ``None`` keeps their paths.
        deleted: Mark the items deleted.
    """

    key: str
    value: str
    path: str | None = None
    deleted: bool = False


@dataclass(slots=True)
class Checkpoint:
    """Marker meaning "everything yielded so far matches this state".

    Attributes:
        state: The sync state to save once preceding items are durable.
    """

    state: SyncState


@dataclass(frozen=True, slots=True)
class Column:
    """A metadata column in the browse view.

    Attributes:
        key: Metadata key, e.g. ``"mail"``.
        label: Column heading, e.g. ``"Primary email address"``.
        format: How to show the value: ``text``, ``bool`` (a check or a
            cross), ``datetime`` or ``list`` (comma-separated).
    """

    key: str
    label: str
    format: Literal["text", "bool", "datetime", "list"] = "text"


@dataclass(frozen=True, slots=True)
class ItemTypeInfo:
    """Describes an item type for the browse UI.

    Attributes:
        id: Item type ID, e.g. ``"message"``.
        label: Human-readable label.
        icon: Icon name used by the web UI.
        columns: Metadata shown as columns when browsing. A plain string is
            a text column headed by its key.
        preview: Whether the UI can preview content of this type.
        media_type: What the stored content is: ``application/json``
            (shown and compared as JSON) or ``message/rfc822`` (an email,
            shown as a message).
        extension: File extension for downloads, without the dot.
        exports: Export formats offered for items of this type, e.g.
            ``("ics",)``; see :meth:`BackupModule.export`.
    """

    id: str
    label: str
    icon: str = "file"
    columns: tuple[Column | str, ...] = ()
    preview: bool = False
    media_type: str = "application/json"
    extension: str = "json"
    exports: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class EventType:
    """A module-specific notification event.

    Attributes:
        id: Event ID, unique within the module, e.g. ``"ca_policy_changed"``.
        label: Human-readable name shown in notification settings.
        default_severity: Severity used unless the admin changes it.
    """

    id: str
    label: str
    default_severity: Severity = Severity.INFO


@dataclass(slots=True)
class HealthReport:
    """Result of :meth:`BackupModule.health_check`.

    Attributes:
        ok: True if the module can work.
        messages: Human-readable findings.
        missing_permissions: Required Graph permissions that are not granted.
        details: Extra information (e.g. counts of discoverable objects).
    """

    ok: bool
    messages: list[str] = field(default_factory=list)
    missing_permissions: set[str] = field(default_factory=set)
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ExtraWanted:
    """An item that needs an extra copy (see :meth:`BackupModule.extra_copies`).

    Attributes:
        item_key: The item's key.
        size: Size of its stored content in bytes, to batch requests.
        change_key: The stored version's ``change_key`` metadata, if it
            has one, so a module can tell whether the copy it gets is of
            the same version.
    """

    item_key: str
    size: int
    change_key: str | None = None


@dataclass(frozen=True, slots=True)
class StoredItem:
    """An item version selected for restore or export, as read from the catalog.

    Attributes:
        object: The protected object it belongs to.
        version: The item version (content is loaded lazily via ``read``).
        read: Call to stream the stored content.
        extras: Names of the extra copies stored with it (see
            :meth:`BackupModule.extra_copies`).
        read_extra: Call with a copy's name to stream that copy.
        size: Size of the stored content (what ``read`` streams) in bytes.
    """

    object: ProtectedObject
    version: ItemVersion
    read: Callable[[], AsyncIterator[bytes]]
    extras: frozenset[str] = frozenset()
    read_extra: Callable[[str], AsyncIterator[bytes]] | None = None
    size: int = 0


@dataclass(frozen=True, slots=True)
class RestoreRequest:
    """What to restore and where.

    Attributes:
        items: Items to restore.
        target: Where to restore to; ``None`` means the original location.
            Its meaning is module-specific (e.g. another mailbox ID).
        options: Module-specific options (e.g. restore folder name,
            overwrite policy).
    """

    items: list[StoredItem]
    target: ProtectedObject | None = None
    options: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class RestoreResult:
    """Outcome of a restore.

    Attributes:
        restored: Number of items written.
        skipped: Number of items skipped (e.g. already present).
        failed: Number of items that could not be written.
        errors: Error messages, one per failed item (the first ones).
        folders_created: Folders the restore created, by path.
    """

    restored: int = 0
    skipped: int = 0
    failed: int = 0
    errors: list[str] = field(default_factory=list)
    folders_created: list[str] = field(default_factory=list)

    def fail(self, message: str, limit: int = 100) -> None:
        """Count a failed item and keep its message (up to ``limit``)."""
        self.failed += 1
        if len(self.errors) < limit:
            self.errors.append(message)


@dataclass(frozen=True, slots=True)
class ExportRequest:
    """What to export and in which format.

    Attributes:
        items: Items to export.
        format: Format ID, one of the module's :meth:`BackupModule.export_formats`.
        options: Module-specific options.
    """

    items: list[StoredItem]
    format: str
    options: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ExportFile:
    """One file produced by an export.

    Attributes:
        path: Path inside the export archive.
        content: File content.
    """

    path: str
    content: bytes | AsyncIterable[bytes]


@dataclass(slots=True)
class ModuleContext:
    """Everything a module may use while running.

    Attributes:
        tenant_id: Entra tenant ID being backed up.
        config: The module's settings (an instance of its ``config_model``).
        graph: Graph client authenticated for the current job (backup or
            restore app).
        log: Structured logger bound with job and module fields.
        cancel: Set when the job is cancelled; long loops should check it.
        progress: Callback to report progress within the current object,
            e.g. ``progress(done=10, total=200, message="Inbox", unit="items")``.
            ``total`` may be ``None`` when unknown; ``unit`` names what
            ``done`` counts (default: steps).
        reader: During a restore, a client authenticated as the Backup app,
            for reads the Restore app has no permission for (e.g. whether a
            message is still in the mailbox). ``None`` otherwise.
        current_items: During a backup, returns the object's current (not
            deleted) items whose metadata field equals a value, as the
            catalog has them, by item key with their metadata:
            ``await current_items("folder_id", fid)``. For comparing a full
            listing with what is stored. An item whose current version is
            in another repository than the backup's comes with empty
            metadata (see :meth:`BackupModule.state_for_new_repository`).
            ``None`` otherwise.
    """

    tenant_id: str
    config: BaseModel
    graph: GraphClient
    log: Any
    cancel: asyncio.Event = field(default_factory=asyncio.Event)
    progress: Callable[..., None] = lambda **_: None
    reader: GraphClient | None = None
    current_items: Callable[[str, str], Awaitable[dict[str, dict[str, Any]]]] | None = None

    def check_cancelled(self) -> None:
        """Raise :class:`asyncio.CancelledError` if the job was cancelled.

        Raises:
            asyncio.CancelledError: If cancellation was requested.
        """
        if self.cancel.is_set():
            raise asyncio.CancelledError("job cancelled")


class BackupModule(abc.ABC):
    """Base class for a backup workload such as Exchange or Entra ID.

    Subclasses set the class attributes and implement :meth:`discover`,
    :meth:`backup`, :meth:`item_types` and :meth:`required_permissions`.
    Restore, export, events and health checks have defaults.

    Attributes:
        id: Module ID, lowercase, e.g. ``"exchange"``. Must equal the entry
            point name it is registered under.
        display_name: Name shown in the UI.
        description: One-line description shown in the UI.
        version: Module version, recorded with every backup it makes. Bump
            it when the stored form of items changes: the first run with a
            new version stores the new form without change alerts.
        config_model: Pydantic model of the module's settings; it must be
            constructible with no arguments (all fields have defaults). The
            UI renders it as a form.
        object_noun: Singular and plural name of its protected objects in
            the UI, e.g. ``("mailbox", "mailboxes")``.
        parallel_objects: How many protected objects a job backs up at the
            same time. Raise it when Microsoft throttles per object (Exchange
            limits each mailbox separately), not per tenant.
    """

    id: ClassVar[str]
    display_name: ClassVar[str]
    description: ClassVar[str] = ""
    version: ClassVar[str] = "0.0.0"
    config_model: ClassVar[type[BaseModel]] = EmptyConfig
    object_noun: ClassVar[tuple[str, str]] = ("object", "objects")
    parallel_objects: ClassVar[int] = 1

    @abc.abstractmethod
    def required_permissions(self, config: BaseModel, *, restore: bool) -> set[str]:
        """Return the Microsoft Graph application permissions needed.

        Args:
            config: The module's settings.
            restore: True for the restore app's permissions, False for the
                backup app's (read-only) permissions.

        Returns:
            Permission names, e.g. ``{"Mail.Read"}``.
        """

    def optional_permissions(self, config: BaseModel) -> set[str]:
        """Name the backup permissions a backup can run without.

        They are still requested when the tenant's permissions are updated,
        but a backup job does not refuse to start without them; the module
        does less instead (e.g. keeps no restore copies).

        Args:
            config: The module's settings.

        Returns:
            A subset of the backup permissions; empty by default.
        """
        return set()

    @abc.abstractmethod
    def discover(self, ctx: ModuleContext) -> AsyncIterator[ProtectedObject]:
        """List the objects this module can protect.

        Args:
            ctx: Module context.

        Returns:
            Async iterator of protected objects.
        """

    @abc.abstractmethod
    def backup(
        self, ctx: ModuleContext, obj: ProtectedObject, state: SyncState
    ) -> AsyncIterator[ItemVersion | GroupChange | Checkpoint]:
        """Back up one protected object incrementally.

        Args:
            ctx: Module context.
            obj: The object to back up.
            state: State saved at the last checkpoint (empty on first run).

        Returns:
            Async iterator of item versions, group changes and checkpoints.
        """

    @abc.abstractmethod
    def item_types(self) -> list[ItemTypeInfo]:
        """Describe this module's item types for the browse UI.

        Returns:
            Item type descriptions.
        """

    async def estimate(
        self, ctx: ModuleContext, obj: ProtectedObject, state: SyncState
    ) -> int | None:
        """Estimate how many items the next backup of an object will process.

        Used for progress and the time-left estimate; it should be cheap
        (a few requests). The count is in the same unit as the items the
        backup yields.

        Args:
            ctx: Module context.
            obj: The object about to be backed up.
            state: Its saved state.

        Returns:
            The expected number of items, or ``None`` if unknown.
        """
        return None

    def state_for_new_repository(self, state: SyncState) -> SyncState:
        """Return the state to back up an object into another repository from.

        A backup that goes to a different repository than the object's last
        one must yield every current item again: the catalog stores each in
        the new repository, even if unchanged, so that repository alone
        holds the object. Keep only what finds deletions and renames; drop
        anything that skips items, such as delta tokens.
        :attr:`ModuleContext.current_items` returns items whose current
        version is in another repository without their metadata, so
        comparisons with it re-read them.

        Args:
            state: The state saved by the backup into the other repository.

        Returns:
            The state to start from; empty by default (a first backup).
        """
        return SyncState()

    def extra_copies(self, config: BaseModel) -> tuple[str, ...]:
        """Name the extra copies kept of each item, besides its content.

        An extra copy is another form of the same item that a restore needs,
        such as Exchange's own export of a message. After each object's
        backup the core asks :meth:`fetch_extras` for every current item that
        lacks one, so items backed up before a copy existed get it too.

        Args:
            config: Module settings.

        Returns:
            Copy names, e.g. ``("fts",)``; empty by default.
        """
        return ()

    def extra_label(self, name: str) -> str:
        """Progress text while fetching an extra copy.

        Args:
            name: Copy name.

        Returns:
            Text shown as the current step.
        """
        return name

    def fetch_extras(
        self, ctx: ModuleContext, obj: ProtectedObject, name: str, items: list[ExtraWanted]
    ) -> AsyncIterator[tuple[str, bytes]]:
        """Fetch one kind of extra copy for some items.

        Items that are gone or fail are left out; they are asked for again
        after the next backup. Raise to stop for this object (for example
        when a permission is missing); the backup itself still succeeds.

        Args:
            ctx: Module context.
            obj: The protected object.
            name: Copy name, one of :meth:`extra_copies`.
            items: Items to fetch it for.

        Returns:
            Async iterator of ``(item_key, data)``.

        Raises:
            NotSupportedError: If the module keeps no extra copies.
        """
        raise NotSupportedError(f"{self.id} keeps no extra copies")

    @classmethod
    def supports_restore(cls) -> bool:
        """Whether the module implements :meth:`restore`."""
        return cls.restore is not BackupModule.restore

    async def restore(self, ctx: ModuleContext, request: RestoreRequest) -> RestoreResult:
        """Write items back to Microsoft 365.

        Args:
            ctx: Module context (with the restore app's Graph client).
            request: What to restore and where.

        Returns:
            The outcome.

        Raises:
            NotSupportedError: If the module cannot restore.
        """
        raise NotSupportedError(f"{self.id} does not support restore")

    def export_formats(self) -> list[str]:
        """Return the export formats this module offers (e.g. ``["eml"]``).

        Returns:
            Format IDs, by default those of its item types; empty if export
            is not supported.
        """
        return sorted({f for t in self.item_types() for f in t.exports})

    def export(self, config: BaseModel, request: ExportRequest) -> AsyncIterator[ExportFile]:
        """Produce portable files from backed-up items.

        Export works from what is stored only: no Microsoft 365 access.

        Args:
            config: The module's settings.
            request: What to export and in which format.

        Returns:
            Async iterator of export files.

        Raises:
            NotSupportedError: If the format is not supported.
        """
        raise NotSupportedError(f"{self.id} does not support export to {request.format}")

    def event_types(self) -> list[EventType]:
        """Return module-specific notification events.

        Returns:
            Event types; empty by default.
        """
        return []

    def change_event(self, item_type: str, change: str, version: ItemVersion) -> str | None:
        """Classify a change found by a backup as an alert, or ignore it.

        Called for each item that was added, changed or deleted in an object
        that already had a backup (never for a first backup, where
        everything is new). Changes with the same event ID in one job run
        are sent as a single alert listing the items.

        Args:
            item_type: The item's type.
            change: ``new``, ``changed`` or ``deleted``.
            version: The new version (content not loaded).

        Returns:
            One of the IDs from :meth:`event_types`, or ``None``.
        """
        return None

    async def health_check(self, ctx: ModuleContext) -> HealthReport:
        """Check that the module can work (permissions, connectivity).

        The default implementation reports healthy; modules should override
        it to try a cheap read.

        Args:
            ctx: Module context.

        Returns:
            The health report.
        """
        return HealthReport(ok=True)
