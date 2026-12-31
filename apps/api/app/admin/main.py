"""The admin panel app: `uvicorn app.admin.main:app --port 8001` (tracker row 62)."""

from __future__ import annotations

import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles

from app.admin import backlog_source, health_watch
from app.admin.action_routes import router as action_router
from app.admin.ai_costs import router as ai_costs_router
from app.admin.auth_routes import router as auth_router
from app.admin.backlog_page import router as backlog_router
from app.admin.config import get_admin_settings
from app.admin.firewall import router as firewall_router
from app.admin.guards import RedirectTo, redirect
from app.admin.log_rules_page import router as log_rules_router
from app.admin.logs import router as logs_router
from app.admin.mailbox import router as mailbox_router
from app.admin.netlock import NetworkLockMiddleware, parse_networks
from app.admin.pages import router as pages_router
from app.admin.requests_by_ip import router as requests_by_ip_router
from app.core.config import get_settings
from app.core.logging import configure_logging


def create_admin_app() -> FastAPI:
    settings = get_admin_settings()
    # A bad setting stops the service rather than opening it.
    allowed = parse_networks(settings.admin_allowed_networks)
    configure_logging(get_settings().env)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        # Row 115: records when each home page item turned red or amber.
        stop = threading.Event()
        if settings.admin_health_watch:
            threading.Thread(
                target=health_watch.run_forever, args=(stop,), daemon=True, name="health-watch"
            ).start()
        # Row 171: keeps a copy of the backlog from GitHub.
        if settings.admin_backlog_repo:
            threading.Thread(
                target=backlog_source.run_forever, args=(stop,), daemon=True, name="backlog"
            ).start()
        yield
        stop.set()

    app = FastAPI(
        title="Perfect Day admin",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )

    @app.exception_handler(RedirectTo)
    async def _redirect(request: Request, exc: RedirectTo) -> Response:
        return redirect(exc.url)

    @app.get("/healthz", response_class=PlainTextResponse)
    def healthz() -> str:
        return "ok"

    app.include_router(auth_router)
    app.include_router(pages_router)
    app.include_router(action_router)
    app.include_router(ai_costs_router)
    app.include_router(mailbox_router)
    app.include_router(logs_router)
    app.include_router(requests_by_ip_router)
    app.include_router(firewall_router)
    app.include_router(log_rules_router)
    app.include_router(backlog_router)
    # The stylesheet (a file: the CSP allows no inline <style>). Behind the same lock.
    app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")

    app.add_middleware(
        NetworkLockMiddleware,
        allowed=allowed,
        refused_ip=settings.fortigate_lan_ip,
        edge_host=settings.admin_edge_host,
    )
    return app


app = create_admin_app()
