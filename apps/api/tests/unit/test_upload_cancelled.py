"""A browser that goes away while its photo is being read, on the real app with the
production middleware. No database: the body is read before anything is stored. Guest
uploads, profile pictures and "nothing is left behind" are in the integration file."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
import structlog
from structlog.testing import capture_logs

from app.core.auth import get_current_user
from app.core.database import get_db
from app.main import create_app
from app.middleware.rate_limit import RateLimitMiddleware


@pytest.fixture(autouse=True)
def fresh_photo_log(monkeypatch):
    """A logger capture_logs can see: the module's own is cached by the first test to log."""
    monkeypatch.setattr("app.routers.v1.photos.log", structlog.get_logger())


@pytest.fixture
def app(monkeypatch):
    app = create_app()
    app.add_middleware(RateLimitMiddleware)  # left out when ENV=test
    monkeypatch.setattr(
        "app.middleware.rate_limit.limiter._check_request_limit",
        lambda request, *a, **k: setattr(request.state, "view_rate_limit", None),
    )
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=uuid.uuid4())
    app.dependency_overrides[get_db] = lambda: None
    return app


async def _upload_then(app, then) -> list[int]:
    messages = [{"type": "http.request", "body": b"\xff\xd8\xff" + b"0" * 97, "more_body": True}]

    async def receive():
        return messages.pop(0) if messages else then()

    statuses: list[int] = []

    async def send(message):
        if message["type"] == "http.response.start":
            statuses.append(message["status"])

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/v1/photos",
        "raw_path": b"/v1/photos",
        "query_string": b"",
        "root_path": "",
        "headers": [(b"host", b"test"), (b"content-type", b"image/jpeg")],
        "client": ("127.0.0.1", 50000),
        "server": ("test", 80),
    }
    try:
        await app(scope, receive, send)
    except Exception:  # noqa: BLE001, S110 — Starlette re-raises what no handler took
        pass
    assert messages == [], "the route did not start reading the body"
    return statuses


async def test_a_cancelled_upload_is_an_info_line(app):
    with capture_logs() as logs:
        await _upload_then(app, lambda: {"type": "http.disconnect"})
    assert logs == [{"event": "upload_cancelled", "log_level": "info", "received_bytes": 100}]


async def test_any_other_failure_while_reading_is_still_an_error(app):
    def broken():
        raise RuntimeError("the server's own fault")

    with capture_logs() as logs:
        statuses = await _upload_then(app, broken)
    assert statuses == [500]
    assert [(e["event"], e["log_level"]) for e in logs] == [("unhandled_exception", "error")]
