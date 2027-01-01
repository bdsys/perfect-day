"""Row 160: every answer of the API tells browsers not to frame it or guess its file type."""

from __future__ import annotations

import pytest
from httpx import ASGITransport, AsyncClient, Response

from app.main import create_app

ORIGIN = "http://localhost:3000"


@pytest.fixture
async def api():
    app = create_app()

    @app.get("/v1/boom")
    async def boom():
        raise RuntimeError("boom")

    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


def assert_protected(r: Response) -> None:
    # get_list: a header sent twice would show as two values.
    assert r.headers.get_list("x-frame-options") == ["DENY"]
    assert r.headers.get_list("content-security-policy") == ["frame-ancestors 'none'"]
    assert r.headers.get_list("x-content-type-options") == ["nosniff"]


async def test_an_ordinary_answer(api):
    r = await api.get("/healthz")
    assert r.status_code == 200
    assert_protected(r)


async def test_an_unknown_address(api):
    r = await api.get("/v1/nothing-here")
    assert r.status_code == 404
    assert_protected(r)


async def test_a_refused_sign_in(api):
    r = await api.get("/v1/diaries")
    assert r.status_code == 401
    assert_protected(r)


async def test_an_error_nothing_handled(api):
    r = await api.get("/v1/boom")
    assert r.status_code == 500
    assert_protected(r)


async def test_the_browsers_permission_question(api):
    """CORS answers this one before the app's inner middleware sees it."""
    r = await api.options(
        "/v1/diaries", headers={"Origin": ORIGIN, "Access-Control-Request-Method": "GET"}
    )
    assert r.status_code == 200
    assert r.headers["access-control-allow-origin"] == ORIGIN
    assert_protected(r)
