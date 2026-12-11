"""Backup repositories: create, connect, list, recovery kit."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from mailsafehouse.api.deps import AdminDep, ServicesDep, ViewerDep, client_ip
from mailsafehouse.core import settings_store
from mailsafehouse.core.audit import audit
from mailsafehouse.core.branding import Branding
from mailsafehouse.core.generation import mark_connected
from mailsafehouse.core.services import Services, repo_passphrase_context
from mailsafehouse.db.models import RepositoryConfig
from mailsafehouse.jobs.retention import keep_days
from mailsafehouse.storage.backends import FilesystemBackend
from mailsafehouse.storage.repository import Repository, RepositoryError

router = APIRouter(prefix="/api/v1/repositories", tags=["repositories"])

MIN_PASSPHRASE = 12


class RepositoryIn(BaseModel):
    """Create a new repository, or connect one that already exists."""

    mode: Literal["create", "connect"] = "create"
    name: str = Field("Primary", min_length=1, max_length=128)
    location: str = Field(
        "", max_length=1024, description="Folder inside the backup volume; empty = its root"
    )
    passphrase: str = Field(max_length=1024)


class RepositoryOut(BaseModel):
    """A repository as listed."""

    id: int
    name: str
    backend: str
    location: str
    repo_id: str
    created_at: datetime
    blobs: int | None = None
    stored_bytes: int | None = None
    raw_bytes: int | None = None
    error: str | None = None
    keep_days: int | None = None


class CreatedRepository(RepositoryOut):
    """A newly created or connected repository, with its recovery kit."""

    recovery_kit: str


def resolve_location(root: Path, location: str) -> Path:
    """Turn a user-entered folder into a path inside the backup volume.

    Args:
        root: The backup volume (``MAILSAFEHOUSE_REPOSITORY_PATH``).
        location: Absolute path under ``root``, or a path relative to it.

    Returns:
        The resolved path.

    Raises:
        ValueError: If the path leaves the backup volume.
    """
    root = root.resolve()
    candidate = Path(location.strip() or ".")
    path = (candidate if candidate.is_absolute() else root / candidate).resolve()
    if path != root and root not in path.parents:
        raise ValueError(
            f"the repository must be inside the backup volume {root}; mount other disks"
            " or network shares below it"
        )
    return path


def recovery_kit(repo: RepositoryConfig, passphrase: str, config: bytes, product: str) -> str:
    """Write the recovery kit: everything needed to open the backups without this server.

    Args:
        repo: The repository row.
        passphrase: Repository passphrase.
        config: The repository's ``config`` object (holds the wrapped key).
        product: Product name for the heading.

    Returns:
        Plain text to download and keep offline.
    """
    return "\n".join(
        [
            f"{product} repository recovery kit",
            "=" * 60,
            "",
            "KEEP THIS SAFE AND OFFLINE. Anyone with this kit and a copy of the",
            "repository can read every backup in it. Without the passphrase the",
            "backups cannot be read by anyone, including you.",
            "",
            f"Repository name:  {repo.name}",
            f"Repository ID:    {repo.repo_id}",
            f"Location:         {repo.location}",
            f"Created:          {datetime.now(UTC):%Y-%m-%d %H:%M} UTC",
            "",
            f"Passphrase:       {passphrase}",
            "",
            "To use the backups on a new server: install Mail Safehouse, restore",
            "the newest backup of its database (the catalog of what is in the",
            "repository), then check Settings > Backup storage. Without that",
            "database, 'Connect existing repository' (the folder that holds the",
            "repository and this passphrase) keeps every backup safe, but they",
            "cannot be browsed or restored until the catalog can be rebuilt.",
            "",
            "Copy of the repository 'config' file (contains the encrypted",
            "repository key; restore it if the file in the repository is lost):",
            "",
            config.decode(),
            "",
        ]
    )


async def _product(services: Services) -> str:
    async with services.db.session() as s:
        return (await settings_store.load(s, Branding)).product_name


async def _stats(services: Services, repo: RepositoryConfig) -> RepositoryOut:
    out = RepositoryOut(
        id=repo.id,
        name=repo.name,
        keep_days=keep_days(repo),
        backend=repo.backend,
        location=repo.location,
        repo_id=repo.repo_id,
        created_at=repo.created_at,
    )
    try:
        stats = (await services.open_repository(repo)).stats()
    except (RepositoryError, OSError) as exc:
        out.error = str(exc)
        return out
    out.blobs, out.stored_bytes, out.raw_bytes = stats.blobs, stats.stored_bytes, stats.raw_bytes
    return out


class StorageDefaults(BaseModel):
    """Where repositories may be created."""

    root: str
    min_passphrase: int


@router.get("/defaults", response_model=StorageDefaults)
async def storage_defaults(services: ServicesDep, _: AdminDep) -> StorageDefaults:
    """Return the backup volume path that repositories must be inside."""
    return StorageDefaults(
        root=str(services.settings.repository_path), min_passphrase=MIN_PASSPHRASE
    )


@router.get("", response_model=list[RepositoryOut])
async def list_repositories(services: ServicesDep, _: ViewerDep) -> list[RepositoryOut]:
    """List repositories with their size."""
    async with services.db.session() as s:
        repos = list(
            (await s.execute(select(RepositoryConfig).order_by(RepositoryConfig.id))).scalars()
        )
    return [await _stats(services, r) for r in repos]


@router.post("", response_model=CreatedRepository, status_code=status.HTTP_201_CREATED)
async def add_repository(
    body: RepositoryIn, request: Request, services: ServicesDep, principal: AdminDep
) -> CreatedRepository:
    """Create a new repository, or connect an existing one (new server, disaster recovery).

    The passphrase is stored encrypted with the server's master key so
    scheduled backups can open the repository; the recovery kit returned
    here is the copy for safe keeping.
    """
    try:
        path = resolve_location(services.settings.repository_path, body.location)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    if body.mode == "create" and len(body.passphrase) < MIN_PASSPHRASE:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"use a passphrase of at least {MIN_PASSPHRASE} characters",
        )
    async with services.db.session() as s:
        clash = await s.execute(
            select(func.count())
            .select_from(RepositoryConfig)
            .where((RepositoryConfig.location == str(path)) | (RepositoryConfig.name == body.name))
        )
        if clash.scalar_one():
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "a repository with this name or location is already set up",
            )

    backend = FilesystemBackend(path)
    try:
        if body.mode == "create":
            if path.exists() and any(path.iterdir()) and not await backend.exists("config"):
                raise RepositoryError(
                    "the folder is not empty; choose an empty folder or a new subfolder"
                )
            repo = await Repository.init(backend, body.passphrase)
        else:
            repo = await Repository.open(backend, body.passphrase)
            # This database knows none of its backups: retention must not
            # reclaim their space (see core.generation).
            await mark_connected(repo)
    except RepositoryError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    except OSError as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, f"cannot use {path}: {exc.strerror}"
        ) from exc

    row = RepositoryConfig(
        name=body.name,
        backend="filesystem",
        location=str(path),
        repo_id=repo.config["id"],
        passphrase_enc="",
    )
    row.passphrase_enc = services.secrets.encrypt(
        body.passphrase.encode(), repo_passphrase_context(row)
    )
    async with services.db.session() as s:
        s.add(row)
        await s.flush()
        await audit(
            s,
            principal.username,
            f"repository.{body.mode}",
            target=row.repo_id,
            details={"name": row.name, "location": row.location},
            ip=client_ip(request),
        )
        await s.refresh(row)
    kit = recovery_kit(row, body.passphrase, await backend.get("config"), await _product(services))
    out = await _stats(services, row)
    return CreatedRepository(**out.model_dump(), recovery_kit=kit)


@router.get("/{repo_pk}/recovery-kit", response_class=PlainTextResponse)
async def download_recovery_kit(
    repo_pk: int, request: Request, services: ServicesDep, principal: AdminDep
) -> PlainTextResponse:
    """Download the recovery kit again (contains the passphrase; audited)."""
    async with services.db.session() as s:
        repo = await s.get(RepositoryConfig, repo_pk)
        if repo is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no such repository")
        await audit(
            s,
            principal.username,
            "repository.recovery_kit",
            target=repo.repo_id,
            ip=client_ip(request),
        )
    passphrase = services.secrets.decrypt(
        repo.passphrase_enc, repo_passphrase_context(repo)
    ).decode()
    config = await services.backend_for(repo).get("config")
    kit = recovery_kit(repo, passphrase, config, await _product(services))
    return PlainTextResponse(
        kit,
        headers={
            "Content-Disposition": f'attachment; filename="recovery-kit-{repo.repo_id}.txt"',
            "Cache-Control": "no-store",
        },
    )
