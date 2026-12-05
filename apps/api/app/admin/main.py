"""The admin panel app: `uvicorn app.admin.main:app --port 8001` (tracker row 62)."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.responses import PlainTextResponse

from app.admin.config import get_admin_settings
from app.admin.netlock import NetworkLockMiddleware, parse_networks
from app.core.config import get_settings
from app.core.logging import configure_logging


def create_admin_app() -> FastAPI:
    settings = get_admin_settings()
    # A bad setting stops the service rather than opening it.
    allowed = parse_networks(settings.admin_allowed_networks)
    configure_logging(get_settings().env)

    app = FastAPI(title="Perfect Day admin", docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/healthz", response_class=PlainTextResponse)
    def healthz() -> str:
        return "ok"

    app.add_middleware(
        NetworkLockMiddleware, allowed=allowed, refused_ip=settings.fortigate_lan_ip
    )
    return app


app = create_admin_app()
