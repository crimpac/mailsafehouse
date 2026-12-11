"""FastAPI application factory."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, status
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from mailsafehouse import __version__
from mailsafehouse.api import (
    routes_auth,
    routes_branding,
    routes_browse,
    routes_jobs,
    routes_modules,
    routes_notifications,
    routes_repositories,
    routes_restore,
    routes_retention,
    routes_setup,
    routes_system,
    routes_users,
)
from mailsafehouse.auth.local import has_local_admin, issue_setup_token
from mailsafehouse.core.logging import get_logger
from mailsafehouse.core.services import Services
from mailsafehouse.setup import connect


def create_app(services: Services) -> FastAPI:
    """Build the API application.

    Args:
        services: Process services; disposed when the app shuts down.

    Returns:
        The FastAPI app.
    """

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        """Issue a setup token if needed; dispose of services on shutdown."""
        await _announce_setup_token(services)
        if await connect.recover_interrupted(services):
            get_logger(__name__).warning("setup.connect_interrupted")
        yield
        await services.aclose()

    app = FastAPI(
        title="Mail Safehouse API",
        version=__version__,
        description="Self-hosted, modular Microsoft 365 backup.",
        lifespan=lifespan,
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )
    app.state.services = services
    app.include_router(routes_system.router)
    app.include_router(routes_auth.router)
    app.include_router(routes_users.router)
    app.include_router(routes_branding.router)
    app.include_router(routes_modules.router)
    app.include_router(routes_setup.router)
    app.include_router(routes_repositories.router)
    app.include_router(routes_jobs.router)
    app.include_router(routes_browse.router)
    app.include_router(routes_notifications.router)
    app.include_router(routes_retention.router)
    app.include_router(routes_restore.router)
    if services.settings.web_dir and (services.settings.web_dir / "index.html").is_file():
        _mount_web_ui(app, services.settings.web_dir)
    return app


# The UI loads only its own scripts and styles. Inline style *attributes* set
# through the CSSOM (React's style prop) are not affected by style-src.
WEB_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'none'; "
    "form-action 'self'; frame-ancestors 'none'"
)


def _mount_web_ui(app: FastAPI, web_dir: Path) -> None:
    """Serve the single-page web UI: hashed assets, root files, else ``index.html``.

    Hashed files under ``/assets`` are cached for a year; ``index.html`` is
    never cached so a new release is picked up at once. Unknown paths return
    ``index.html`` so client-side routes such as ``/users`` work on reload.
    """
    root = web_dir.resolve()
    app.mount("/assets", StaticFiles(directory=root / "assets", check_dir=False), name="web-assets")
    headers = {"Content-Security-Policy": WEB_CSP}

    @app.get("/{path:path}", include_in_schema=False)
    async def web_ui(path: str) -> FileResponse:
        """Return a root file of the UI or the app shell."""
        if path.startswith("api/"):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "not found")
        candidate = (root / path).resolve()
        if path and candidate.is_file() and candidate.parent == root:
            return FileResponse(
                candidate, headers=headers | {"Cache-Control": "public, max-age=3600"}
            )
        return FileResponse(root / "index.html", headers=headers | {"Cache-Control": "no-cache"})


async def _announce_setup_token(services: Services) -> None:
    """Print a one-time setup token while no break-glass admin exists.

    The token is needed to create the first admin in the web UI, so only
    someone who can read the container log (i.e. administers the host) can
    claim a new installation. A new token is issued at every start until an
    admin exists.
    """
    try:
        async with services.db.session() as s:
            if await has_local_admin(s):
                return
            token = await issue_setup_token(s)
    except Exception:  # database not reachable yet; /healthz will show it
        get_logger(__name__).exception("setup.token_failed")
        return
    get_logger(__name__).warning(
        "setup.token",
        setup_token=token,
        message=(
            f"Open {services.settings.base_url} and enter this setup token"
            " to create the first administrator."
        ),
    )
