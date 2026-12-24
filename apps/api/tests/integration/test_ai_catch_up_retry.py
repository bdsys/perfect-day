"""Drafts skipped before someone agreed to the AI are made even if the queue was down at
the moment they agreed. Never for someone who has not agreed."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

from httpx import AsyncClient
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AiDraftJob, Diary, Entry, LLMGeneration, User
from tests.fixtures.factories import make_diary, make_entry, make_event, make_user

PASSWORD = "Password1!"  # noqa: S105
ENQUEUE = "app.workers.tasks.enqueue_entry_draft"


async def _skipped_entry(db: AsyncSession, diary: Diary, *, days_ago: float = 1) -> Entry:
    """An entry with an event and no draft ever tried, as the worker leaves it."""
    entry = await make_entry(db, diary, title=None, body_markdown=None)
    await make_event(db, entry=entry, payload={"summary": "Swim"})
    entry.created_at = datetime.now(UTC) - timedelta(days=days_ago)
    await db.commit()
    return entry


async def _agreed(db: AsyncSession, user: User, ago: timedelta) -> None:
    await db.execute(
        update(User).where(User.id == user.id).values(ai_agreed_at=datetime.now(UTC) - ago)
    )
    await db.commit()


async def _run() -> list:
    """Run the beat job; returns the entries it queued."""
    from app.workers.beat_tasks import _retry_ai_catch_up

    with patch(ENQUEUE, new=AsyncMock()) as queued:
        await _retry_ai_catch_up()
    return [c.args[0] for c in queued.await_args_list]


async def test_queue_down_at_the_agreement_is_made_up_later(
    client: AsyncClient, db_session: AsyncSession
):
    owner = await make_user(db_session, email="catchup-down@example.com", ai_agreed=False)
    entry = await _skipped_entry(db_session, await make_diary(db_session, owner))
    r = await client.post("/v1/auth/login", json={"email": owner.email, "password": PASSWORD})
    auth = {"Authorization": f"Bearer {r.json()['access_token']}"}
    with patch(ENQUEUE, new=AsyncMock(side_effect=ConnectionError("broker down"))) as down:
        r = await client.post("/v1/auth/ai-agreement", headers=auth)
    assert r.status_code == 200, r.text
    assert r.json()["ai_agreed_at"] is not None
    assert down.await_count == 1

    # Straight after the agreement the request may still be queuing them itself.
    assert await _run() == []
    await _agreed(db_session, owner, timedelta(minutes=11))
    assert await _run() == [entry.id]


async def test_never_without_an_agreement_or_for_an_account_being_deleted(
    client: AsyncClient, db_session: AsyncSession
):
    not_agreed = await make_user(db_session, ai_agreed=False)
    await _skipped_entry(db_session, await make_diary(db_session, not_agreed))
    leaving = await make_user(db_session)
    await _skipped_entry(db_session, await make_diary(db_session, leaving))
    leaving.ai_agreed_at = datetime.now(UTC) - timedelta(hours=1)
    leaving.deleted_at = datetime.now(UTC)
    leaving.hard_delete_after = datetime.now(UTC) + timedelta(days=7)
    await db_session.commit()

    assert await _run() == []


async def test_leaves_alone_what_is_queued_drafted_or_newer_than_the_agreement(
    client: AsyncClient, db_session: AsyncSession
):
    owner = await make_user(db_session)
    diary = await make_diary(db_session, owner)
    over_plan = await make_diary(db_session, owner, name="Second")  # read-only on Free
    await _skipped_entry(db_session, over_plan)
    waiting = await _skipped_entry(db_session, diary)
    db_session.add(AiDraftJob(entry_id=waiting.id, run_after=datetime.now(UTC)))
    tried = await _skipped_entry(db_session, diary)
    db_session.add(
        LLMGeneration(entry_id=tried.id, model="m", prompt_hash="h", status="failed", mode="events")
    )
    await _skipped_entry(db_session, diary, days_ago=0)
    await _agreed(db_session, owner, timedelta(hours=1))

    assert await _run() == []


async def test_an_entry_that_never_gets_a_draft_is_tried_three_times(
    client: AsyncClient, db_session: AsyncSession
):
    owner = await make_user(db_session)
    entry = await _skipped_entry(db_session, await make_diary(db_session, owner))
    await _agreed(db_session, owner, timedelta(hours=1))

    runs = [await _run() for _ in range(5)]

    assert runs == [[entry.id]] * 3 + [[]] * 2


async def test_the_catch_up_cap_counts_what_was_drafted_already(
    client: AsyncClient, db_session: AsyncSession
):
    """At most MAX_CATCH_UP old entries per agreement, newest first, retries included."""
    owner = await make_user(db_session)
    diary = await make_diary(db_session, owner)
    await _agreed(db_session, owner, timedelta(hours=1))
    done = await _skipped_entry(db_session, diary)
    db_session.add(
        LLMGeneration(
            entry_id=done.id, model="m", prompt_hash="h", status="success", mode="events"
        )
    )
    done.body_markdown = "We swam."
    waiting = [await _skipped_entry(db_session, diary) for _ in range(2)]
    for n, entry in enumerate(waiting):
        entry.entry_date = (datetime.now(UTC) - timedelta(days=n)).date()
    await db_session.commit()

    with patch("app.services.ai_catch_up.MAX_CATCH_UP", 2):
        assert await _run() == [waiting[0].id]


def test_the_retry_is_on_the_beat_schedule():
    from app.workers.celery_app import celery_app

    tasks = {e["task"] for e in celery_app.conf.beat_schedule.values()}
    assert "app.workers.beat_tasks.retry_ai_catch_up" in tasks
