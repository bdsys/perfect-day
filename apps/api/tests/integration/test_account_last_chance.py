"""The "last chance" email, the day before a deleted account is gone for good (row 49).

An hourly task queues it once per deletion, from 24 hours before the deadline. Its link and
the first email's both work until one of them, or signing in, restores the account.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select, update

from app.core.database import get_session_factory
from app.models import EmailOutbox, EmailToken, User
from app.services.account_restore import queue_last_chance
from app.services.email.outbox import send_one
from app.workers.email_tasks import _send_last_chances
from tests.integration.sharing_helpers import register
from tests.integration.test_account_restore_link import (
    RESTORE,
    _delete,
    _deleted,
    _mails,
    _sign_in,
    _token,
    _use,
    _user,
)
from tests.integration.test_email_outbox import FakeSender

SUBJECT = "Last chance to restore your Perfect Day account"
HOUR = timedelta(hours=1)
DAY = timedelta(days=1)


async def _age(db, email: str, left: timedelta) -> datetime:
    """Make the deletion old: *left* remains before the deadline. Returns the deadline.
    Its token, its first email and deleted_at move with it, as time would have done."""
    now = datetime.now(tz=UTC)
    deadline = now + left
    user = await _user(db, email)
    uid = user.id
    await db.execute(
        update(User)
        .where(User.id == uid)
        .values(deleted_at=deadline - timedelta(days=7), hard_delete_after=deadline)
    )
    await db.execute(
        update(EmailToken)
        .where(EmailToken.user_id == uid, EmailToken.used_at.is_(None))
        .values(expires_at=deadline)
    )
    await db.execute(
        update(EmailOutbox)
        .where(EmailOutbox.user_id == uid)
        .values(created_at=deadline - timedelta(days=7))
    )
    await db.commit()
    return deadline


async def _last_chances(db, email: str) -> list[EmailOutbox]:
    return [m for m in await _mails(db, email) if m.subject == SUBJECT]


async def test_sent_the_day_before_with_the_deadline(client: AsyncClient, db_session):
    email = "lc-due@example.com"
    headers = await register(client, email)
    await client.post(
        "/v1/diaries", json={"name": "Junipers diary", "timezone": "UTC"}, headers=headers
    )
    await _delete(client, headers)
    deadline = await _age(db_session, email, DAY - HOUR / 2)

    await _send_last_chances()

    (mail,) = await _last_chances(db_session, email)
    hour = deadline.hour % 12 or 12
    when = f"{deadline:%B} {deadline.day} at {hour}:{deadline:%M %p} UTC"
    assert when in mail.text_body and when in mail.html_body
    assert "Juniper" not in mail.subject + mail.text_body + mail.html_body
    raw = _token(mail)
    row = await db_session.scalar(
        select(EmailToken)
        .where(EmailToken.user_id == mail.user_id, EmailToken.used_at.is_(None))
        .order_by(EmailToken.created_at.desc())
        .limit(1)
    )
    assert row.expires_at == deadline
    assert (await _use(client, raw)).status_code == 204


async def test_not_before_the_last_day(client: AsyncClient, db_session):
    email = "lc-early@example.com"
    await _deleted(client, db_session, email)
    await _age(db_session, email, DAY + HOUR)

    await _send_last_chances()

    assert await _last_chances(db_session, email) == []


async def test_once_however_often_the_task_runs(client: AsyncClient, db_session):
    """A beat restart, a second run in the hour, two runs at once."""
    email = "lc-once@example.com"
    await _deleted(client, db_session, email)
    await _age(db_session, email, DAY - HOUR)

    await asyncio.gather(_send_last_chances(), _send_last_chances())
    await _send_last_chances()

    assert len(await _last_chances(db_session, email)) == 1


async def test_missed_hours_make_it_late_not_lost(client: AsyncClient, db_session):
    email = "lc-missed@example.com"
    await _deleted(client, db_session, email)
    await _age(db_session, email, HOUR)

    await _send_last_chances()

    assert len(await _last_chances(db_session, email)) == 1


async def test_both_links_work_until_one_is_used(client: AsyncClient, db_session):
    """The first email promises its link works until the deadline: it still does."""
    first_used, second_used = "lc-first@example.com", "lc-second@example.com"
    for email in (first_used, second_used):
        _, first = await _deleted(client, db_session, email)
        await _age(db_session, email, DAY - HOUR)
        await _send_last_chances()
        second = _token((await _last_chances(db_session, email))[0])
        assert second != first
        use, other = (first, second) if email == first_used else (second, first)

        assert (await _use(client, use)).status_code == 204
        assert (await _use(client, other)).status_code == 400


async def test_not_sent_once_restored(client: AsyncClient, db_session):
    email = "lc-restored@example.com"
    await _deleted(client, db_session, email)
    await _age(db_session, email, DAY - HOUR)
    assert (await client.post(RESTORE, headers=await _sign_in(client, email))).status_code == 204

    await _send_last_chances()

    assert await _last_chances(db_session, email) == []


async def test_a_waiting_one_never_goes_after_a_restore(client: AsyncClient, db_session):
    email = "lc-waiting@example.com"
    await _deleted(client, db_session, email)
    await _age(db_session, email, DAY - HOUR)
    await _send_last_chances()
    mail_id = (await _last_chances(db_session, email))[0].id
    assert (await client.post(RESTORE, headers=await _sign_in(client, email))).status_code == 204
    sender = FakeSender()

    await send_one(db_session, mail_id, sender, datetime.now(tz=UTC) + timedelta(minutes=1))

    assert sender.calls == []
    assert (await _last_chances(db_session, email))[0].status == "skipped"


async def test_a_late_one_never_goes_after_the_deadline(client: AsyncClient, db_session):
    email = "lc-late@example.com"
    await _deleted(client, db_session, email)
    deadline = await _age(db_session, email, HOUR)
    await _send_last_chances()
    mail_id = (await _last_chances(db_session, email))[0].id
    sender = FakeSender()

    await send_one(db_session, mail_id, sender, deadline)

    assert sender.calls == []


@pytest.mark.parametrize(
    ("case", "values"),
    [
        ("unconfirmed", {"email_verified_at": None}),
        ("blocked", {"hard_delete_after": None}),
        ("past", {"hard_delete_after": datetime(2026, 1, 1, tzinfo=UTC)}),
        ("admin", {"is_admin": True}),
    ],
)
async def test_who_never_gets_one(client: AsyncClient, db_session, case, values):
    email = f"lc-{case}@example.com"
    await _deleted(client, db_session, email)
    await _age(db_session, email, DAY - HOUR)
    await db_session.execute(update(User).where(User.email == email).values(**values))
    await db_session.commit()
    user_id = (await _user(db_session, email)).id

    await _send_last_chances()
    # Also if the account changed after the task picked it.
    async with get_session_factory()() as db:
        assert await queue_last_chance(db, user_id, datetime.now(tz=UTC)) is False

    assert await _last_chances(db_session, email) == []


async def test_deleted_again_gets_its_own(client: AsyncClient, db_session):
    email = "lc-again@example.com"
    await _deleted(client, db_session, email)
    await _age(db_session, email, DAY - HOUR)
    await _send_last_chances()
    headers = await _sign_in(client, email)
    assert (await client.post(RESTORE, headers=headers)).status_code == 204
    await _delete(client, headers)
    await _send_last_chances()
    assert len(await _last_chances(db_session, email)) == 1  # six days early

    await _age(db_session, email, DAY - HOUR)
    await _send_last_chances()

    assert len(await _last_chances(db_session, email)) == 2


async def test_one_bad_account_leaves_the_others_alone(
    client: AsyncClient, db_session, monkeypatch
):
    from app.services import account_restore

    good, bad = "lc-good@example.com", "lc-bad@example.com"
    for email in (bad, good):
        await _deleted(client, db_session, email)
        await _age(db_session, email, DAY - HOUR)
    bad_id = (await _user(db_session, bad)).id
    real = account_restore.queue_last_chance

    async def queue(db, user_id, now):
        if user_id == bad_id:
            raise RuntimeError("boom")
        return await real(db, user_id, now)

    monkeypatch.setattr(account_restore, "queue_last_chance", queue)

    await _send_last_chances()

    assert len(await _last_chances(db_session, good)) == 1
    left = await db_session.scalar(
        select(func.count()).select_from(EmailOutbox).where(EmailOutbox.subject == SUBJECT)
    )
    assert left == 1
