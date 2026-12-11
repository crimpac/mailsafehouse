"""Restore: preview what a restore covers, and start one."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, status

from mailsafehouse.api.deps import RestoreDep, ServicesDep, client_ip
from mailsafehouse.api.routes_jobs import RunOut, _run_out
from mailsafehouse.jobs.restore import Preview, RestoreScope, RestoreSpec, preview, queue_restore

router = APIRouter(prefix="/api/v1/restores", tags=["restore"])


@router.post("/preview", response_model=Preview)
async def restore_preview(scope: RestoreScope, services: ServicesDep, _: RestoreDep) -> Preview:
    """Count the items a restore would cover (nothing is written)."""
    try:
        return await preview(services, scope)
    except LookupError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc


@router.post("", response_model=RunOut, status_code=status.HTTP_202_ACCEPTED)
async def start_restore(
    spec: RestoreSpec, request: Request, services: ServicesDep, principal: RestoreDep
) -> RunOut:
    """Queue a restore. It runs on a worker, like a backup, and shows as a run."""
    try:
        run = await queue_restore(services, spec, principal.username, ip=client_ip(request))
    except LookupError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    return _run_out(run)
