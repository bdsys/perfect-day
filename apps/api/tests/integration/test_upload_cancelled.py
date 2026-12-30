"""A browser that goes away in the middle of an upload.

It is ordinary (a locked phone, a closed tab, a dead spot), so it is an info line, not
`unhandled_exception`, and leaves nothing behind. Anything else that breaks while the
body is read is still an error.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
import structlog
from sqlalchemy import func, select
from structlog.testing import capture_logs

from app.middleware.rate_limit import RateLimitMiddleware
from app.models import GuestPhoto, Photo, UserAvatar
from tests.integration.party_helpers import _owner
from tests.integration.photo_helpers import read_fixture, register_and_login


@pytest.fixture(autouse=True)
def fresh_photo_log(monkeypatch):
    """A logger capture_logs can see: the module's own is cached by the first test to log."""
    monkeypatch.setattr("app.routers.v1.photos.log", structlog.get_logger())


@pytest.fixture
def counted(monkeypatch) -> list[tuple[str, str]]:
    """The upload tries counted for Grafana: (sender, outcome)."""
    seen: list[tuple[str, str]] = []
    monkeypatch.setattr("app.middleware.upload_count.record_upload", lambda *a: seen.append(a))
    return seen


COUNTED_AS = {"photos": "account", "guest": "guest"}


@pytest.fixture
def prod_app(client):
    """The app with the middleware production has and the test environment leaves out."""
    from app.main import create_app

    app = create_app()
    app.add_middleware(RateLimitMiddleware)
    return app


async def _send_part_of_a_body(app, method: str, path: str, headers: dict[str, str], then):
    """Send the start of a photo, then whatever *then* does. Returns the statuses sent."""
    messages = [
        {"type": "http.request", "body": read_fixture("sample.jpg")[:200], "more_body": True}
    ]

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
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [
            (b"host", b"test"),
            (b"content-type", b"image/jpeg"),
            (b"content-length", b"5000"),
            *((k.lower().encode(), v.encode()) for k, v in headers.items()),
        ],
        "client": ("127.0.0.1", 50000),
        "server": ("test", 80),
    }
    try:
        await app(scope, receive, send)
    except Exception:  # noqa: BLE001, S110 — Starlette re-raises what no handler took
        pass
    assert messages == [], "the route did not start reading the body"
    return statuses


def _gone():
    return {"type": "http.disconnect"}


def _broken():
    raise RuntimeError("the server's own fault")


async def _targets(client, email: str) -> dict[str, tuple[str, str, dict[str, str]]]:
    """Every route that reads a picture as its raw body: method, path, headers."""
    owner, did = await _owner(client, f"owner-{email}", tier="family", name="Mum")
    r = await client.post(
        f"/v1/diaries/{did}/photo-requests",
        json={"day": datetime.now(tz=UTC).date().isoformat()},
        headers=owner,
    )
    assert r.status_code == 201, r.text
    token = r.json()["link"]["token"]
    r = await client.post(f"/v1/public/{token}/photo-senders", json={"name": "Gran"})
    assert r.status_code == 201, r.text
    signed_in = await register_and_login(client, email)
    return {
        "photos": ("POST", "/v1/photos", signed_in),
        "guest": ("POST", f"/v1/public/{token}/photos", {"X-Photo-Secret": r.json()["secret"]}),
        "avatar": ("PUT", "/v1/auth/me/avatar", signed_in),
    }


def _keys(s3_client, bucket) -> set[str]:
    return {o["Key"] for o in s3_client.list_objects_v2(Bucket=bucket).get("Contents", [])}


@pytest.mark.parametrize("route", ["photos", "guest", "avatar"])
async def test_a_cancelled_upload_is_info_and_stores_nothing(
    client, prod_app, db_session, s3_client, photos_bucket, counted, route
):
    method, path, headers = (await _targets(client, f"gone-{route}@example.com"))[route]
    before = _keys(s3_client, photos_bucket)

    with capture_logs() as logs:
        await _send_part_of_a_body(prod_app, method, path, headers, _gone)

    assert [e for e in logs if e["log_level"] in ("error", "critical")] == []
    cancelled = [e for e in logs if e["event"] == "upload_cancelled"]
    assert len(cancelled) == 1
    assert cancelled[0]["log_level"] == "info"
    assert cancelled[0]["received_bytes"] == 200
    assert set(cancelled[0]) == {"event", "log_level", "received_bytes"}
    assert _keys(s3_client, photos_bucket) == before
    for model in (Photo, GuestPhoto, UserAvatar):
        count = (await db_session.execute(select(func.count()).select_from(model))).scalar_one()
        assert count == 0, model.__name__
    # A profile picture is not a photo upload.
    assert counted == ([(COUNTED_AS[route], "cut_off")] if route in COUNTED_AS else [])


@pytest.mark.parametrize("route", ["photos", "guest"])
async def test_a_real_failure_while_reading_is_still_an_error(client, prod_app, counted, route):
    method, path, headers = (await _targets(client, f"broken-{route}@example.com"))[route]
    with capture_logs() as logs:
        statuses = await _send_part_of_a_body(prod_app, method, path, headers, _broken)
    assert statuses == [500]
    errors = [e for e in logs if e["event"] == "unhandled_exception"]
    assert len(errors) == 1 and errors[0]["log_level"] == "error"
    assert counted == [(COUNTED_AS[route], "error")]
    assert not [e for e in logs if e["event"] == "upload_cancelled"]
