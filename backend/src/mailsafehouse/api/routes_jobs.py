"""Backup jobs and their runs."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

import procrastinate.exceptions
from croniter import croniter
from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from mailsafehouse.api.deps import (
    AdminDep,
    OperatorDep,
    RestoreDep,
    ServicesDep,
    ViewerDep,
    client_ip,
)
from mailsafehouse.core import runlog
from mailsafehouse.core.audit import audit
from mailsafehouse.core.services import Services
from mailsafehouse.db.models import (
    BackupJob,
    JobRun,
    JobRunLog,
    RepositoryConfig,
    RunKind,
    RunStatus,
    UserRole,
)
from mailsafehouse.jobs.liveness import is_live, live_run

router = APIRouter(prefix="/api/v1", tags=["jobs"])


class JobIn(BaseModel):
    """Create or replace a backup job."""

    name: str = Field(min_length=1, max_length=128)
    enabled: bool = True
    schedule: str = Field(
        "0 22 * * *", max_length=64, description="Cron expression in the server's time zone"
    )
    repository_id: int
    modules: list[str] = Field(min_length=1)
    selection: dict[str, Any] = Field(
        default_factory=dict,
        description=(
            'Per module: {"include": "all" | [external_id, ...], "exclude": [external_id, ...]}'
        ),
    )

    @field_validator("selection")
    @classmethod
    def _valid_selection(cls, v: dict[str, Any]) -> dict[str, Any]:
        for module_id, rules in v.items():
            if not isinstance(rules, dict):
                raise ValueError(f"selection for {module_id} must be an object")
            include = rules.get("include", "all")
            exclude = rules.get("exclude", [])
            ids_ok = isinstance(include, list) and all(isinstance(i, str) for i in include)
            if include != "all" and not ids_ok:
                raise ValueError(f"{module_id}: include must be 'all' or a list of IDs")
            if include != "all" and not include:
                raise ValueError(f"{module_id}: choose at least one item to back up")
            if not isinstance(exclude, list) or not all(isinstance(i, str) for i in exclude):
                raise ValueError(f"{module_id}: exclude must be a list of IDs")
            if set(rules) - {"include", "exclude"}:
                raise ValueError(f"{module_id}: unknown selection keys")
        return v

    @field_validator("schedule")
    @classmethod
    def _valid_cron(cls, v: str) -> str:
        v = " ".join(v.split())
        if len(v.split()) != 5 or not croniter.is_valid(v):
            raise ValueError("use a 5-field cron expression, e.g. '0 22 * * *'")
        return v


class RunOut(BaseModel):
    """A job run."""

    id: int
    job_id: int | None
    kind: RunKind
    status: RunStatus
    requested_by: str
    queued_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    error: str | None
    stats: dict[str, Any]
    progress: dict[str, Any]
    stop_requested: bool
    job_name: str | None = None


class JobOut(BaseModel):
    """A backup job with its latest run and next scheduled time."""

    id: int
    name: str
    enabled: bool
    schedule: str
    repository_id: int
    modules: list[str]
    selection: dict[str, Any]
    next_run_at: datetime | None
    last_run: RunOut | None


def _run_out(r: JobRun, job_name: str | None = None) -> RunOut:
    return RunOut(
        job_name=job_name,
        id=r.id,
        job_id=r.job_fk,
        kind=r.kind,
        status=r.status,
        requested_by=r.requested_by,
        queued_at=r.queued_at,
        started_at=r.started_at,
        finished_at=r.finished_at,
        error=r.error,
        stats=dict(r.stats or {}),
        progress=dict(r.progress or {}),
        stop_requested=r.stop_requested_at is not None,
    )


def next_run(job: BackupJob, tz: str) -> datetime | None:
    """Return when a job's schedule next fires.

    Args:
        job: The job.
        tz: Server time zone the schedule is written in.

    Returns:
        The next time, or ``None`` if the job is disabled.
    """
    if not job.enabled:
        return None
    nxt: datetime = croniter(job.schedule, datetime.now(ZoneInfo(tz))).get_next(datetime)
    return nxt


async def _job_out(s: AsyncSession, services: Services, job: BackupJob) -> JobOut:
    last = (
        await s.execute(
            select(JobRun).where(JobRun.job_fk == job.id).order_by(JobRun.id.desc()).limit(1)
        )
    ).scalar_one_or_none()
    return JobOut(
        id=job.id,
        name=job.name,
        enabled=job.enabled,
        schedule=job.schedule,
        repository_id=job.repository_fk,
        modules=list(job.modules),
        selection=dict(job.selection or {}),
        next_run_at=next_run(job, services.settings.timezone),
        last_run=_run_out(last) if last else None,
    )


async def _check(s: AsyncSession, services: Services, body: JobIn, job_id: int | None) -> None:
    unknown = [m for m in body.modules if m not in services.registry]
    if unknown:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, f"unknown modules: {', '.join(unknown)}"
        )
    if await s.get(RepositoryConfig, body.repository_id) is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "no such repository")
    clash = (
        await s.execute(select(BackupJob.id).where(BackupJob.name == body.name))
    ).scalar_one_or_none()
    if clash is not None and clash != job_id:
        raise HTTPException(status.HTTP_409_CONFLICT, "a job with this name already exists")


@router.get("/jobs", response_model=list[JobOut])
async def list_jobs(services: ServicesDep, _: ViewerDep) -> list[JobOut]:
    """List backup jobs."""
    async with services.db.session() as s:
        jobs = (await s.execute(select(BackupJob).order_by(BackupJob.name))).scalars().all()
        return [await _job_out(s, services, j) for j in jobs]


@router.post("/jobs", response_model=JobOut, status_code=status.HTTP_201_CREATED)
async def create_job(
    body: JobIn, request: Request, services: ServicesDep, principal: OperatorDep
) -> JobOut:
    """Create a backup job."""
    async with services.db.session() as s:
        await _check(s, services, body, None)
        job = BackupJob(
            name=body.name,
            enabled=body.enabled,
            schedule=body.schedule,
            repository_fk=body.repository_id,
            modules=body.modules,
            selection=body.selection,
        )
        s.add(job)
        await s.flush()
        await audit(
            s,
            principal.username,
            "jobs.create",
            target=job.name,
            details=body.model_dump(),
            ip=client_ip(request),
        )
        return await _job_out(s, services, job)


@router.put("/jobs/{job_id}", response_model=JobOut)
async def update_job(
    job_id: int, body: JobIn, request: Request, services: ServicesDep, principal: OperatorDep
) -> JobOut:
    """Replace a backup job's settings."""
    async with services.db.session() as s:
        job = await s.get(BackupJob, job_id)
        if job is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no such job")
        await _check(s, services, body, job_id)
        job.name, job.enabled, job.schedule = body.name, body.enabled, body.schedule
        job.repository_fk, job.modules, job.selection = (
            body.repository_id,
            body.modules,
            body.selection,
        )
        await audit(
            s,
            principal.username,
            "jobs.update",
            target=job.name,
            details=body.model_dump(),
            ip=client_ip(request),
        )
        return await _job_out(s, services, job)


@router.delete("/jobs/{job_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_job(
    job_id: int, request: Request, services: ServicesDep, principal: AdminDep
) -> Response:
    """Delete a backup job. Its backups stay in the repository and catalog."""
    async with services.db.session() as s:
        job = await s.get(BackupJob, job_id)
        if job is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no such job")
        await s.delete(job)
        await audit(s, principal.username, "jobs.delete", target=job.name, ip=client_ip(request))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/jobs/{job_id}/run", status_code=status.HTTP_202_ACCEPTED)
async def run_job_now(
    job_id: int, request: Request, services: ServicesDep, principal: OperatorDep
) -> dict[str, str]:
    """Queue a job to run now."""
    async with services.db.session() as s:
        job = await s.get(BackupJob, job_id)
        if job is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no such job")
        if (running := await live_run(s, job_id)) is not None:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                f"{job.name} is already running (run {running.id}). Stop it first, or wait.",
            )
        try:
            await services.enqueue_backup(job_id, principal.username)
        except procrastinate.exceptions.AlreadyEnqueued as exc:
            raise HTTPException(
                status.HTTP_409_CONFLICT, "this job is already queued to run"
            ) from exc
        await audit(s, principal.username, "jobs.run", target=job.name, ip=client_ip(request))
    return {"status": "queued"}


@router.post("/runs/{run_id}/stop", response_model=RunOut)
async def stop_run(
    run_id: int, request: Request, services: ServicesDep, principal: RestoreDep
) -> RunOut:
    """Ask a running job to stop.

    The worker notices within seconds, stores what it has already read and
    ends the run as stopped; the next run continues from there. A run whose
    worker has stopped responding is marked stopped at once, and so is a
    restore still waiting for a worker. Restore operators may stop restores
    only.
    """
    async with services.db.session() as s:
        run = await s.get(JobRun, run_id, with_for_update=True)
        if run is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no such run")
        if principal.role is UserRole.RESTORE_OPERATOR and run.kind is not RunKind.RESTORE:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "your role does not allow this")
        waiting = run.kind is RunKind.RESTORE and run.status is RunStatus.QUEUED
        if run.status is not RunStatus.RUNNING and not waiting:
            raise HTTPException(status.HTTP_409_CONFLICT, "this run is not running")
        now = datetime.now(UTC)
        run.stop_requested_at = now
        run.stop_requested_by = principal.username
        if waiting:
            run.status = RunStatus.CANCELLED
            run.finished_at = now
            run.error = f"Stopped by {principal.username} before it started."
            run.progress = {"phase": "done"}
        elif not is_live(run, now):
            run.status = RunStatus.CANCELLED
            run.finished_at = now
            run.error = (
                f"Stopped by {principal.username}. The worker was not responding, so the run"
                " was ended here; what was stored is kept."
            )
            run.progress = dict(run.progress or {}) | {"phase": "done", "active": []}
        await audit(
            s,
            principal.username,
            "jobs.stop",
            target=str(run_id),
            details={"job_id": run.job_fk},
            ip=client_ip(request),
        )
        await s.flush()
        return _run_out(run)


LOG_BATCH = 2000


@router.get("/runs", response_model=list[RunOut])
async def list_runs(
    services: ServicesDep,
    _: ViewerDep,
    job_id: int | None = None,
    active: bool = False,
    limit: int = Query(50, ge=1, le=500),
) -> list[RunOut]:
    """List recent runs, newest first; with ``active``, only running or queued ones."""
    stmt = (
        select(JobRun, BackupJob.name)
        .outerjoin(BackupJob, BackupJob.id == JobRun.job_fk)
        .order_by(JobRun.id.desc())
        .limit(limit)
    )
    if job_id is not None:
        stmt = stmt.where(JobRun.job_fk == job_id)
    if active:
        stmt = stmt.where(JobRun.status.in_([RunStatus.RUNNING, RunStatus.QUEUED]))
    async with services.db.session() as s:
        return [_run_out(r, name) for r, name in (await s.execute(stmt)).all()]


@router.get("/runs/{run_id}/log", response_class=StreamingResponse)
async def download_run_log(run_id: int, services: ServicesDep, _: ViewerDep) -> StreamingResponse:
    """Download a run's own log as text, oldest line first."""
    async with services.db.session() as s:
        run = await s.get(JobRun, run_id)
        if run is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no such run")
        started = run.started_at or run.queued_at
        head = (
            f"# Mail Safehouse, run {run.id} ({run.kind.value}), requested by"
            f" {run.requested_by}, started {started.isoformat()}, {run.status.value}\n"
        )
        if ctx := (run.stats or {}).get("context"):
            repo = ctx.get("repository") or {}
            head += (
                f"# Tenant {ctx.get('tenant_id', '')} ({ctx.get('tenant_domain', '')}),"
                f" repository {repo.get('name', '')} ({repo.get('repo_id', '')}),"
                f" Mail Safehouse {ctx.get('version', '')}\n"
            )

    async def lines() -> AsyncIterator[bytes]:
        """Yield the log in batches, never all of it at once."""
        yield head.encode()
        after, any_line = 0, False
        while True:
            async with services.db.session() as s:
                batch = (
                    await s.execute(
                        select(JobRunLog.id, JobRunLog.entry)
                        .where(JobRunLog.run_fk == run_id, JobRunLog.id > after)
                        .order_by(JobRunLog.id)
                        .limit(LOG_BATCH)
                    )
                ).all()
            if not batch:
                break
            any_line = True
            after = batch[-1][0]
            yield "".join(runlog.render(dict(e)) + "\n" for _, e in batch).encode()
        if not any_line:
            yield (
                b"# No log was kept for this run: it ran before run logs were kept, or its"
                b" log was older than housekeeping keeps.\n"
            )

    return StreamingResponse(
        lines(),
        media_type="text/plain; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="run-{run_id}.log"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/runs/{run_id}", response_model=RunOut)
async def get_run(run_id: int, services: ServicesDep, _: ViewerDep) -> RunOut:
    """Return one run with its per-object statistics."""
    async with services.db.session() as s:
        run = await s.get(JobRun, run_id)
        if run is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no such run")
        return _run_out(run)
