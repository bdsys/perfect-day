"""The email limits hold when requests arrive together: the count and the new email are
one step per person. An unknown address waits and answers exactly like a known one."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update

from app.models import EmailOutbox, User
from tests.integration.race_helpers import blocked_or_done, paused_before_commit

SEND = "/v1/auth/email/confirm/send"
FORGOT = "/v1/auth/password/forgot"
PASSWORD = "Password1!"  # noqa: S105


async def _two_at_once(client, db_engine, path: str, **kwargs) -> tuple[list, bool]:
    """Both answers, and whether the second request waited for the first."""
    async with paused_before_commit(client, path) as pause:
        first = asyncio.create_task(client.post(path, **kwargs))
        await pause.wait_reached()
        second = asyncio.create_task(client.post(path, **kwargs))
        waited = await blocked_or_done(db_engine, second)
        pause.go.set()
        return list(await asyncio.gather(first, second)), waited


async def _register(client, email: str) -> dict[str, str]:
    r = await client.post(
        "/v1/auth/register", json={"ai_agreement": True, "email": email, "password": PASSWORD}
    )
    assert r.status_code == 201, r.text
    client.cookies.clear()
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def _emails(db_session, email: str, kind: str) -> int:
    return await db_session.scalar(
        select(func.count())
        .select_from(EmailOutbox)
        .where(EmailOutbox.to_address == email, EmailOutbox.kind == kind)
    )


async def test_confirm_email_sent_once_for_two_requests_at_once(client, db_session, db_engine):
    email = "limit-confirm@example.com"
    auth = await _register(client, email)
    # The sign-up email counts towards the minute: make it an old one.
    await db_session.execute(
        update(EmailOutbox).values(created_at=datetime.now(tz=UTC) - timedelta(minutes=5))
    )
    await db_session.commit()

    answers, _ = await _two_at_once(client, db_engine, SEND, headers=auth)

    assert [r.status_code for r in answers] == [202, 429], [r.text for r in answers]
    assert await _emails(db_session, email, "confirm_email") == 2


async def test_reset_emails_stop_at_three_for_requests_at_once(client, db_session, db_engine):
    email = "limit-reset@example.com"
    await _register(client, email)
    for _ in range(2):
        assert (await client.post(FORGOT, json={"email": email})).status_code == 202

    answers, _ = await _two_at_once(client, db_engine, FORGOT, json={"email": email})

    assert [r.status_code for r in answers] == [202, 202]
    assert await _emails(db_session, email, "password_reset") == 3


async def test_an_unknown_address_waits_and_answers_like_a_known_one(client, db_session, db_engine):
    known = "limit-known@example.com"
    await _register(client, known)

    for_known, known_waited = await _two_at_once(client, db_engine, FORGOT, json={"email": known})
    for_unknown, unknown_waited = await _two_at_once(
        client, db_engine, FORGOT, json={"email": "nobody@example.com"}
    )

    assert (known_waited, unknown_waited) == (True, True)
    assert [(r.status_code, r.content) for r in for_unknown] == [
        (r.status_code, r.content) for r in for_known
    ]
    assert await db_session.scalar(select(func.count()).select_from(User)) == 1
