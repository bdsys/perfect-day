"""Integration tests: the dev mailbox exists only with the log sender in dev/test (row 127)."""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.models import EmailOutbox

URL = "/v1/dev/mailbox"


@pytest_asyncio.fixture
async def mailbox_client(client):
    """The shared client's database wiring, with the mailbox opted in."""
    app = _build_app(ENV="test", DEV_MAILBOX="1")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        yield ac


async def _add(db_session, user, to, subject, age_min, body="body"):
    db_session.add(
        EmailOutbox(
            user_id=user.id,
            to_address=to,
            kind="confirm_email",
            subject=subject,
            text_body=body,
            created_at=datetime.now(UTC) - timedelta(minutes=age_min),
        )
    )
    await db_session.commit()


async def test_mailbox_lists_latest_for_address(db_session, make_user, mailbox_client):
    client = mailbox_client
    user = await make_user()
    other = await make_user()
    for i in range(12):
        await _add(db_session, user, "Pat@Example.com", f"s{i}", 100 - i)
    await _add(db_session, other, "else@example.com", "other", 0)
    await _add(db_session, user, "pat@example.com", "pruned", -1, body=None)

    r = await client.get(URL, params={"to": "pat@EXAMPLE.com"})
    assert r.status_code == 200
    items = r.json()
    assert len(items) == 10
    assert [i["subject"] for i in items][:3] == ["pruned", "s11", "s10"]
    assert items[0]["text_body"] is None
    assert set(items[1]) == {"kind", "subject", "text_body", "created_at"}
    assert all(i["subject"] != "other" for i in items)

    r = await client.get(URL, params={"to": "nobody@example.com"})
    assert r.json() == []


def _build_app(**env):
    """A fresh app built under the given environment; settings cache cleared either side."""
    from app.core.config import get_settings
    from app.main import create_app

    get_settings.cache_clear()
    try:
        with patch.dict(os.environ, env):
            if env.get("DEV_MAILBOX") is None:
                os.environ.pop("DEV_MAILBOX", None)
            get_settings.cache_clear()
            return create_app()
    finally:
        get_settings.cache_clear()


async def _status(app) -> int:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        return (await ac.get(URL, params={"to": "a@example.com"})).status_code


async def test_mailbox_absent_in_production(client):
    for extra in ({}, {"RESEND_API_KEY": "re_test_key"}):
        app = _build_app(ENV="production", DEV_MAILBOX="1", **extra)
        assert await _status(app) == 404


async def test_mailbox_absent_with_resend_key_in_dev(client):
    app = _build_app(ENV="test", DEV_MAILBOX="1", RESEND_API_KEY="re_test_key")
    assert await _status(app) == 404


async def test_mailbox_absent_without_opt_in(client):
    app = _build_app(ENV="dev")
    assert await _status(app) == 404
