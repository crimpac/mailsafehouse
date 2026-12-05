"""Database tables.

Groups of tables:

* **Configuration:** :class:`Tenant`, :class:`AppRegistration`,
  :class:`ModuleState`, :class:`Setting`, :class:`RepositoryConfig`,
  :class:`BackupJob`, :class:`Asset`.
* **Access:** :class:`UserAccount`, :class:`UserSession`.
* **Catalog** (what is backed up, and when): :class:`ProtectedObjectRow`,
  :class:`SyncStateRow`, :class:`Item`, :class:`ItemVersionRow`.
* **Operations:** :class:`JobRun`, :class:`Event`, :class:`AuditLog`.

Every catalog row carries a tenant reference so multi-tenant support can be
added later without changing the backup format.

Point-in-time rule: an item version is visible "as of T" when
``valid_from <= T`` and (``valid_to`` is null or ``valid_to > T``) and it is
not a deletion marker.
"""

from __future__ import annotations

import enum
from datetime import datetime
from typing import Any, ClassVar

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

NAMING = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

JSON = dict[str, Any]


# Usernames, and every column that records who did something: one limit, so
# whoever can sign in can also be recorded.
USERNAME_MAX = 256


class Base(DeclarativeBase):
    """Declarative base with consistent constraint names for migrations."""

    metadata = MetaData(naming_convention=NAMING)
    type_annotation_map: ClassVar[dict[Any, Any]] = {JSON: JSONB, datetime: DateTime(timezone=True)}


def _now() -> Any:
    return func.now()


# --- enums ------------------------------------------------------------------


class AppPurpose(enum.StrEnum):
    """What an app registration is used for."""

    BACKUP = "backup"
    RESTORE = "restore"
    NOTIFICATIONS = "notifications"
    SIGNIN = "signin"


class RunKind(enum.StrEnum):
    """Kind of job run."""

    BACKUP = "backup"
    RESTORE = "restore"
    EXPORT = "export"
    RETENTION = "retention"
    CHECK = "check"


class RunStatus(enum.StrEnum):
    """Lifecycle of a job run."""

    QUEUED = "queued"
    RUNNING = "running"
    SUCCESS = "success"
    WARNING = "warning"
    FAILED = "failed"
    CANCELLED = "cancelled"


class UserRole(enum.StrEnum):
    """Roles in the web UI."""

    ADMIN = "admin"
    OPERATOR = "operator"
    RESTORE_OPERATOR = "restore_operator"
    AUDITOR = "auditor"


def _enum(cls: type[enum.Enum], name: str) -> Enum:
    return Enum(cls, name=name, values_callable=lambda e: [m.value for m in e])


# --- configuration ----------------------------------------------------------


class Tenant(Base):
    """A connected Microsoft 365 tenant (one for now)."""

    __tablename__ = "tenant"

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(36), unique=True)
    display_name: Mapped[str] = mapped_column(String(256), default="")
    default_domain: Mapped[str] = mapped_column(String(256), default="")
    created_at: Mapped[datetime] = mapped_column(server_default=_now())

    apps: Mapped[list[AppRegistration]] = relationship(back_populates="tenant")


class AppRegistration(Base):
    """An Entra app registration created by the setup wizard."""

    __tablename__ = "app_registration"
    __table_args__ = (UniqueConstraint("tenant_fk", "purpose"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_fk: Mapped[int] = mapped_column(ForeignKey("tenant.id", ondelete="CASCADE"))
    purpose: Mapped[AppPurpose] = mapped_column(_enum(AppPurpose, "app_purpose"))
    client_id: Mapped[str] = mapped_column(String(36))
    object_id: Mapped[str] = mapped_column(String(36))
    cert_thumbprint: Mapped[str] = mapped_column(String(64))
    cert_not_after: Mapped[datetime]
    certificate_pem: Mapped[str] = mapped_column(Text)
    private_key_enc: Mapped[str] = mapped_column(Text, doc="SecretBox-encrypted PEM")
    granted_permissions: Mapped[list[str]] = mapped_column(JSONB, default=list)
    sp_object_id: Mapped[str] = mapped_column(
        String(64), default="", server_default="", doc="Enterprise app (service principal) ID"
    )
    updated_at: Mapped[datetime] = mapped_column(server_default=_now(), onupdate=_now())

    tenant: Mapped[Tenant] = relationship(back_populates="apps")


class ModuleState(Base):
    """Whether a module is enabled, and its settings."""

    __tablename__ = "module_state"

    module_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    config: Mapped[JSON] = mapped_column(default=dict)
    updated_at: Mapped[datetime] = mapped_column(server_default=_now(), onupdate=_now())


class Setting(Base):
    """Key/value settings changed in the UI (e.g. ``notifications``).

    Secret parts of a setting go in ``secret_enc`` (SecretBox-encrypted JSON),
    never in ``value``.
    """

    __tablename__ = "setting"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[JSON] = mapped_column(default=dict)
    secret_enc: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(server_default=_now(), onupdate=_now())


class RepositoryConfig(Base):
    """A backup repository the app writes to."""

    __tablename__ = "repository"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128), unique=True)
    backend: Mapped[str] = mapped_column(String(32), default="filesystem")
    location: Mapped[str] = mapped_column(Text, doc="Path or bucket URL")
    options: Mapped[JSON] = mapped_column(default=dict)
    repo_id: Mapped[str] = mapped_column(String(32), doc="ID from the repository config file")
    passphrase_enc: Mapped[str] = mapped_column(
        Text, doc="SecretBox-encrypted passphrase, so scheduled jobs can open it"
    )
    created_at: Mapped[datetime] = mapped_column(server_default=_now())
    retention: Mapped[JSON] = mapped_column(
        default=dict, doc='{"keep_days": int} or {} to keep forever (see jobs.retention)'
    )
    generation: Mapped[int] = mapped_column(
        BigInteger,
        default=0,
        server_default="0",
        doc="Raised by every catalog commit of a backup; see core.generation",
    )


class BackupJob(Base):
    """A scheduled backup of selected objects of one or more modules."""

    __tablename__ = "backup_job"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128), unique=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    schedule: Mapped[str] = mapped_column(String(64), doc="Cron expression, server time zone")
    repository_fk: Mapped[int] = mapped_column(ForeignKey("repository.id"))
    modules: Mapped[list[str]] = mapped_column(JSONB, default=list)
    selection: Mapped[JSON] = mapped_column(default=dict, doc="Include/exclude rules per module")
    retention: Mapped[JSON] = mapped_column(default=dict)
    created_at: Mapped[datetime] = mapped_column(server_default=_now())


class AuthSource(enum.StrEnum):
    """Where a user account comes from."""

    LOCAL = "local"
    ENTRA = "entra"


class UserAccount(Base):
    """A web UI user.

    * **Entra** users are created on first sign-in; their role comes from the
      ``roles`` claim (app roles) at every sign-in, so removing someone in
      Entra takes effect at their next login.
    * **Local** users are the offline break-glass admins for when Microsoft 365
      is unavailable. They always need a password *and* a TOTP code.
    """

    __tablename__ = "user_account"

    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[AuthSource] = mapped_column(_enum(AuthSource, "auth_source"))
    username: Mapped[str] = mapped_column(
        String(USERNAME_MAX), unique=True, doc="Lowercase; UPN for Entra"
    )
    entra_oid: Mapped[str | None] = mapped_column(String(36), unique=True)
    display_name: Mapped[str] = mapped_column(String(USERNAME_MAX), default="")
    email: Mapped[str] = mapped_column(String(USERNAME_MAX), default="")
    role: Mapped[UserRole | None] = mapped_column(
        _enum(UserRole, "user_role"), doc="Local users: fixed role. Entra: role at last sign-in"
    )
    password_hash: Mapped[str | None] = mapped_column(Text)
    totp_secret_enc: Mapped[str | None] = mapped_column(Text)
    totp_confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    totp_last_step: Mapped[int | None] = mapped_column(
        BigInteger, doc="Time step of the last accepted code; blocks replay"
    )
    recovery_codes: Mapped[list[str]] = mapped_column(JSONB, default=list, doc="Argon2 hashes")
    disabled: Mapped[bool] = mapped_column(Boolean, default=False)
    failed_logins: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(server_default=_now())
    last_login_at: Mapped[datetime | None]


class UserSession(Base):
    """A signed-in browser session. Only a hash of the cookie value is stored."""

    __tablename__ = "user_session"
    __table_args__ = (Index("ix_user_session_expires", "expires_at"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True, doc="SHA-256 of the token")
    user_fk: Mapped[int] = mapped_column(ForeignKey("user_account.id", ondelete="CASCADE"))
    auth_method: Mapped[AuthSource] = mapped_column(_enum(AuthSource, "auth_source"))
    role: Mapped[UserRole] = mapped_column(_enum(UserRole, "user_role"))
    csrf_token: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(server_default=_now())
    last_seen_at: Mapped[datetime]
    expires_at: Mapped[datetime]
    source_ip: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str] = mapped_column(Text, default="")

    user: Mapped[UserAccount] = relationship()


class Asset(Base):
    """Small binary files managed in the UI, such as the branding logo."""

    __tablename__ = "asset"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    content_type: Mapped[str] = mapped_column(String(64))
    data: Mapped[bytes] = mapped_column(LargeBinary)
    sha256: Mapped[str] = mapped_column(String(64))
    updated_at: Mapped[datetime] = mapped_column(server_default=_now(), onupdate=_now())


# --- catalog ----------------------------------------------------------------


class ProtectedObjectRow(Base):
    """A discovered mailbox, drive, site, directory… (see ``sdk.ProtectedObject``)."""

    __tablename__ = "protected_object"
    __table_args__ = (UniqueConstraint("tenant_fk", "module_id", "kind", "external_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_fk: Mapped[int] = mapped_column(ForeignKey("tenant.id", ondelete="CASCADE"))
    module_id: Mapped[str] = mapped_column(String(32))
    kind: Mapped[str] = mapped_column(String(32))
    external_id: Mapped[str] = mapped_column(String(256))
    display_name: Mapped[str] = mapped_column(String(512))
    meta: Mapped[JSON] = mapped_column("metadata", default=dict)
    first_seen_at: Mapped[datetime] = mapped_column(server_default=_now())
    last_seen_at: Mapped[datetime] = mapped_column(server_default=_now())
    gone_at: Mapped[datetime | None] = mapped_column(doc="No longer discovered in the tenant")
    hold: Mapped[bool] = mapped_column(
        Boolean, default=False, doc="Legal hold: retention never removes its backups"
    )
    hold_reason: Mapped[str | None] = mapped_column(Text)
    hold_by: Mapped[str | None] = mapped_column(String(USERNAME_MAX))
    hold_at: Mapped[datetime | None]
    item_count: Mapped[int] = mapped_column(
        BigInteger, default=0, server_default="0", doc="Current items, as of its last backup"
    )
    last_backup_at: Mapped[datetime | None] = mapped_column(
        doc="When its newest current item was stored"
    )


class SyncStateRow(Base):
    """Last checkpointed sync state of a protected object."""

    __tablename__ = "sync_state"

    protected_object_fk: Mapped[int] = mapped_column(
        ForeignKey("protected_object.id", ondelete="CASCADE"), primary_key=True
    )
    state: Mapped[JSON] = mapped_column(default=dict)
    module_version: Mapped[str] = mapped_column(String(32), default="")
    repository_fk: Mapped[int | None] = mapped_column(
        ForeignKey("repository.id", ondelete="SET NULL"),
        doc="Repository the backup that saved it wrote to; another one starts over",
    )
    updated_at: Mapped[datetime] = mapped_column(server_default=_now(), onupdate=_now())


class Item(Base):
    """A backed-up item (message, file, directory object…), across versions."""

    __tablename__ = "item"
    __table_args__ = (UniqueConstraint("protected_object_fk", "item_key"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    protected_object_fk: Mapped[int] = mapped_column(
        ForeignKey("protected_object.id", ondelete="CASCADE")
    )
    item_key: Mapped[str] = mapped_column(String(512))
    item_type: Mapped[str] = mapped_column(String(64))


class ItemVersionRow(Base):
    """One version of an item, valid from ``valid_from`` until ``valid_to``."""

    __tablename__ = "item_version"
    __table_args__ = (
        # One current version per item: the catalog's central invariant.
        Index(
            "ix_item_version_current",
            "item_fk",
            unique=True,
            postgresql_where="valid_to IS NULL",
        ),
        CheckConstraint("valid_to IS NULL OR valid_to >= valid_from", name="window"),
        Index("ix_item_version_window", "item_fk", "valid_from", "valid_to"),
        Index("ix_item_version_repo_expiry", "repository_fk", "valid_to"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    item_fk: Mapped[int] = mapped_column(ForeignKey("item.id", ondelete="CASCADE"))
    run_fk: Mapped[int | None] = mapped_column(ForeignKey("job_run.id", ondelete="SET NULL"))
    repository_fk: Mapped[int] = mapped_column(ForeignKey("repository.id"))
    valid_from: Mapped[datetime]
    valid_to: Mapped[datetime | None]
    deleted: Mapped[bool] = mapped_column(Boolean, default=False)
    name: Mapped[str] = mapped_column(Text, default="")
    path: Mapped[str] = mapped_column(Text, default="")
    modified_at: Mapped[datetime | None]
    size: Mapped[int] = mapped_column(BigInteger, default=0)
    content: Mapped[JSON | None] = mapped_column(doc="ContentRef JSON; null for metadata-only")
    meta: Mapped[JSON] = mapped_column("metadata", default=dict)


# --- operations -------------------------------------------------------------


class JobRun(Base):
    """One execution of a backup, restore, export, retention or check job."""

    __tablename__ = "job_run"
    __table_args__ = (Index("ix_job_run_started", "started_at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    job_fk: Mapped[int | None] = mapped_column(ForeignKey("backup_job.id", ondelete="SET NULL"))
    kind: Mapped[RunKind] = mapped_column(_enum(RunKind, "run_kind"))
    status: Mapped[RunStatus] = mapped_column(
        _enum(RunStatus, "run_status"), default=RunStatus.QUEUED
    )
    requested_by: Mapped[str] = mapped_column(String(USERNAME_MAX), default="scheduler")
    queued_at: Mapped[datetime] = mapped_column(server_default=_now())
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    stats: Mapped[JSON] = mapped_column(default=dict)
    error: Mapped[str | None] = mapped_column(Text)
    progress: Mapped[JSON] = mapped_column(
        default=dict, doc="Live progress while running (see jobs.progress)"
    )
    stop_requested_at: Mapped[datetime | None]
    stop_requested_by: Mapped[str | None] = mapped_column(String(USERNAME_MAX))


class JobRunLog(Base):
    """One line of a job run's own log (see core.runlog)."""

    __tablename__ = "job_run_log"
    __table_args__ = (Index("ix_job_run_log_run", "run_fk", "id"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    run_fk: Mapped[int] = mapped_column(ForeignKey("job_run.id", ondelete="CASCADE"))
    at: Mapped[datetime] = mapped_column(index=True)
    entry: Mapped[JSON] = mapped_column(doc="The line's fields: timestamp, level, event, ...")


class Event(Base):
    """Something worth telling admins about; delivered by the notifier."""

    __tablename__ = "event"
    __table_args__ = (
        Index("ix_event_pending", "created_at", postgresql_where="delivered_at IS NULL"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(server_default=_now())
    type: Mapped[str] = mapped_column(String(64), doc="e.g. job_failed, entra.ca_policy_changed")
    severity: Mapped[str] = mapped_column(String(16))
    subject: Mapped[str] = mapped_column(Text)
    body: Mapped[JSON] = mapped_column(default=dict)
    dedup_key: Mapped[str | None] = mapped_column(String(256), index=True)
    run_fk: Mapped[int | None] = mapped_column(ForeignKey("job_run.id", ondelete="SET NULL"))
    delivered_at: Mapped[datetime | None]
    delivery_error: Mapped[str | None] = mapped_column(Text)
    delivery_status: Mapped[str] = mapped_column(
        String(16),
        default="pending",
        server_default="pending",
        index=True,
        doc="pending, sent, skipped (below threshold or email off), throttled, failed",
    )
    delivery_attempts: Mapped[int] = mapped_column(default=0, server_default="0")
    next_attempt_at: Mapped[datetime | None]


class AuditLog(Base):
    """Append-only record of security-relevant actions."""

    __tablename__ = "audit_log"
    __table_args__ = (Index("ix_audit_log_at", "at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    at: Mapped[datetime] = mapped_column(server_default=_now())
    actor: Mapped[str] = mapped_column(String(USERNAME_MAX))
    action: Mapped[str] = mapped_column(String(64), doc="e.g. restore.start, settings.update")
    target: Mapped[str] = mapped_column(Text, default="")
    details: Mapped[JSON] = mapped_column(default=dict)
    source_ip: Mapped[str | None] = mapped_column(String(64))
