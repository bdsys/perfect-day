"""The layer that applies the general rate limit, on every request in production."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.responses import StreamingResponse
from httpx import ASGITransport, AsyncClient
from slowapi import Limiter
from slowapi.errors import RateLimitExceeded
from starlette.middleware.base import BaseHTTPMiddleware

from app.core.config import get_settings
from app.middleware.rate_limit import RateLimitMiddleware, rate_limited


def _app() -> FastAPI:
    app = FastAPI()
    app.state.limiter = Limiter(key_func=lambda: "somebody", default_limits=["2/minute"])
    app.add_middleware(RateLimitMiddleware)
    app.add_exception_handler(RateLimitExceeded, rate_limited)  # type: ignore[arg-type]

    @app.get("/file")
    async def file() -> StreamingResponse:
        async def parts():
            yield b"one"
            yield b"two"
            raise RuntimeError("the store is down")

        return StreamingResponse(parts())

    @app.get("/")
    async def hello() -> str:
        return "hello"

    return app


async def test_a_file_that_breaks_off_never_looks_finished():
    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    scope = {
        "type": "http", "asgi": {"version": "3.0", "spec_version": "2.4"}, "http_version": "1.1",
        "method": "GET", "scheme": "http", "path": "/file", "raw_path": b"/file",
        "query_string": b"", "root_path": "", "headers": [], "client": ("127.0.0.1", 1),
        "server": ("test", 80),
    }
    with pytest.raises(RuntimeError, match="the store is down"):
        await _app()(scope, receive, send)
    assert [m["type"] for m in sent].count("http.response.start") == 1
    assert [m.get("body") for m in sent[1:]] == [b"one", b"two"]
    assert all(m["more_body"] for m in sent[1:])  # so the server cuts the connection


async def test_the_general_limit_still_counts():
    async with AsyncClient(transport=ASGITransport(_app()), base_url="http://test") as c:
        assert [(await c.get("/")).status_code for _ in range(3)] == [200, 200, 429]
        assert int((await c.get("/")).headers["Retry-After"]) >= 1


def test_production_has_it_and_no_layer_that_ends_a_broken_answer(monkeypatch):
    from app import main

    prod = get_settings().model_copy(update={"env": "production"})
    monkeypatch.setattr(main, "get_settings", lambda: prod)
    layers = [m.cls for m in main.create_app().user_middleware]
    assert RateLimitMiddleware in layers
    assert not [c for c in layers if isinstance(c, type) and issubclass(c, BaseHTTPMiddleware)]
