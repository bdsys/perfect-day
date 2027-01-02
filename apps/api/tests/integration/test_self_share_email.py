"""Row 169: one email when an entry's 24 hours start, for a parent who doesn't open the app
(Andrew, 2027-01-01). Like every email it says nothing of what is in the diary."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select, update

from app.models import EmailOutbox, EntrySelfShare, User
from app.services.email.outbox import SELF_SHARE, send_one
from app.services.email.roundup import unsubscribe_token
from app.services.email.share_notice import queue_notices
from app.services.email.templates import moment
from app.services.self_share import look_at
from app.workers.beat_tasks import _share_entries
from app.workers.utils import db_session as worker_session
from tests.integration.self_share_helpers import add_photo, make_zoo, ready_draft
from tests.integration.talk_helpers import auth

T0 = datetime.now(UTC)
DAY = timedelta(hours=24)
SETTLED = T0 + timedelta(minutes=15)
LA = ZoneInfo("America/Los_Angeles")


@pytest.fixture
async def zoo(client, db_session):
    found = await make_zoo(db_session)
    found.diary.timezone = "America/Los_Angeles"
    await db_session.execute(update(User).values(email_verified_at=T0))
    await db_session.commit()
    return found


async def _look(entry, now: datetime) -> str | None:
    async with worker_session() as db:
        return await look_at(db, entry.id, now)


async def _queue(now: datetime) -> None:
    async with worker_session() as db:
        await queue_notices(db, now)


async def _emails(db) -> list[EmailOutbox]:
    rows = await db.scalars(
        select(EmailOutbox)
        .where(EmailOutbox.kind == SELF_SHARE)
        .order_by(EmailOutbox.created_at, EmailOutbox.to_address)
        .execution_options(populate_existing=True)
    )
    return list(rows)


async def test_the_owner_and_editors_get_one_when_it_has_settled(db_session, zoo):
    await _look(zoo.entry, T0)
    await _queue(SETTLED - timedelta(minutes=1))
    assert await _emails(db_session) == []
    await _queue(SETTLED)
    await _queue(SETTLED + timedelta(minutes=5))
    emails = await _emails(db_session)
    assert {e.user_id for e in emails} == {zoo.sam.id, zoo.ed.id}  # not Mary, who only reads
    assert len(emails) == 2
    when = moment((T0 + DAY).astimezone(LA))
    assert emails[0].subject == "An entry is about to be shared"
    assert f"An entry will be shared with 2 people on {when}, unless you stop it." in (
        emails[0].text_body
    )
    assert "Nobody checks that the story is true, so read it first." in emails[0].text_body
    assert "/diaries" in emails[0].text_body


async def test_it_says_nothing_of_what_is_in_the_diary(db_session, zoo):
    """Resend keeps a copy of every email for 30 days."""
    await _look(zoo.entry, T0)
    await _queue(SETTLED)
    for e in await _emails(db_session):
        blob = " ".join([e.subject, e.text_body, e.html_body, *e.headers.values()])
        for secret in ("Zoo", "Nora", "lions", str(zoo.entry.id), str(zoo.diary.id)):
            assert secret not in blob


async def test_several_at_once_are_one_email(db_session, zoo):
    other = await ready_draft(db_session, zoo.diary, zoo.rule, zoo.sam)
    await _look(zoo.entry, T0)
    await _look(other, T0 + timedelta(minutes=2))
    await _queue(SETTLED + timedelta(minutes=5))
    emails = await _emails(db_session)
    assert [e.subject for e in emails] == ["2 entries are about to be shared"] * 2
    when = moment((T0 + DAY).astimezone(LA))
    assert f"2 entries will be shared, the first on {when}, unless you stop them." in (
        emails[0].text_body
    )


async def test_a_change_moves_the_time_without_a_second_email(db_session, zoo):
    await _look(zoo.entry, T0)
    await _queue(SETTLED)
    await add_photo(db_session, zoo.entry, zoo.sam)
    later = T0 + timedelta(hours=3)
    assert await _look(zoo.entry, later) == "started"
    await _queue(later + timedelta(minutes=20))
    assert len(await _emails(db_session)) == 2


async def test_held_back_and_going_again_is_news_again(db_session, zoo):
    await _look(zoo.entry, T0)
    await _queue(SETTLED)
    zoo.entry.flagged_tokens = ["Oliver"]
    await db_session.commit()
    assert await _look(zoo.entry, SETTLED) == "cleared"
    zoo.entry.flagged_tokens = []
    await db_session.commit()
    later = T0 + timedelta(hours=3)
    assert await _look(zoo.entry, later) == "started"
    await _queue(later + timedelta(minutes=20))
    assert len(await _emails(db_session)) == 4


async def test_changed_before_the_email_it_waits_for_the_new_clock(db_session, zoo):
    """The task hasn't seen the change yet: the time it would name is no longer true."""
    await _look(zoo.entry, T0)
    zoo.entry.body_markdown = "We saw the tigers."
    await db_session.commit()
    await _queue(SETTLED)
    assert await _emails(db_session) == []
    await _look(zoo.entry, SETTLED)
    await _queue(SETTLED + timedelta(minutes=15))
    assert len(await _emails(db_session)) == 2


async def _off(user):
    user.notify_self_share = False


async def _unconfirmed(user):
    user.email_verified_at = None


async def _leaving(user):
    user.deleted_at, user.hard_delete_after = T0, T0 + timedelta(days=7)


@pytest.mark.parametrize("without", [_off, _unconfirmed, _leaving])
async def test_who_gets_none(db_session, zoo, without):
    await without(zoo.ed)
    await db_session.commit()
    await _look(zoo.entry, T0)
    await _queue(SETTLED)
    assert [e.user_id for e in await _emails(db_session)] == [zoo.sam.id]


@pytest.mark.parametrize("what", ["kept", "off", "nothing"])
async def test_one_that_waited_too_long_to_go_is_skipped(client, db_session, zoo, what):
    await _look(zoo.entry, T0)
    await _queue(SETTLED)
    row = next(e for e in await _emails(db_session) if e.user_id == zoo.sam.id)
    if what == "kept":
        url = f"/v1/entries/{zoo.entry.id}/self-share/stop"
        assert (await client.post(url, headers=auth(zoo.ed))).status_code == 200
    elif what == "off":
        zoo.sam.notify_self_share = False
        await db_session.commit()
    sender = AsyncMock(delivers=False)  # or it would skip the test address
    sender.send.return_value = "id"
    async with worker_session() as db:
        await send_one(db, row.id, sender, datetime.now(UTC) + timedelta(minutes=1))
    await db_session.refresh(row)
    assert row.status == ("sent" if what == "nothing" else "skipped")


async def test_the_task_queues_them(db_session, zoo):
    await _share_entries()
    assert await _emails(db_session) == []
    earlier = datetime.now(UTC) + DAY - timedelta(minutes=16)
    await db_session.execute(update(EntrySelfShare).values(shares_at=earlier))
    await db_session.commit()
    await _share_entries()
    assert len(await _emails(db_session)) == 2


async def test_one_click_turns_off_only_this_email(client, db_session, zoo):
    await _look(zoo.entry, T0)
    await _queue(SETTLED)
    row = next(e for e in await _emails(db_session) if e.user_id == zoo.sam.id)
    url = row.headers["List-Unsubscribe"].strip("<>")
    assert "k=share" in url
    path = url[url.index("/v1/") :]
    opened = await client.get(path, follow_redirects=False)
    assert "k=share" in opened.headers["location"]
    await db_session.refresh(zoo.sam)
    assert zoo.sam.notify_self_share is True
    assert (await client.post(path)).status_code == 200
    await db_session.refresh(zoo.sam)
    assert (zoo.sam.notify_self_share, zoo.sam.notify_roundup) == (False, True)


async def test_another_kind_is_refused(client, db_session, zoo):
    params = {"u": str(zoo.sam.id), "t": unsubscribe_token(zoo.sam.id), "k": "other"}
    assert (await client.post("/v1/email/unsubscribe", params=params)).status_code == 400
    await db_session.refresh(zoo.sam)
    assert (zoo.sam.notify_self_share, zoo.sam.notify_roundup) == (True, True)


async def test_it_can_be_turned_off_in_profile(client, zoo):
    me = "/v1/auth/me"
    assert (await client.get(me, headers=auth(zoo.sam))).json()["notify_self_share"] is True
    r = await client.patch(me, json={"notify_self_share": False}, headers=auth(zoo.sam))
    assert r.json()["notify_self_share"] is False
