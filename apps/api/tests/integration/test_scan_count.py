"""A scan stores and cancels the events it reads itself, so its count is right (row 31).

Before, each event went to Celery, so a scan's "entries made" left out entries made
from events it had just read, and a new event that was over was checked twice.
"""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import select, update

import app.workers.tasks as tasks
from app.models import Diary, Event, OAuthToken, ScanJob, ScanRun
from tests.fixtures.factories import make_diary, make_user
from tests.integration.test_name_rule_cap import _google
from tests.integration.test_name_rule_limit import _add_rule, _ago

SWIM = {"field": "title", "op": "contains_word", "value": "Swim"}


@pytest.fixture(autouse=True)
def drafts(client):
    """Drafts are recorded, not queued."""
    with patch("app.workers.tasks.generate_entry_draft") as task:
        yield task


@pytest.fixture
async def scanning(db_session) -> Diary:
    owner = await make_user(db_session, subscription_tier="plus")
    diary = await make_diary(db_session, owner=owner, timezone="UTC")
    db_session.add(
        OAuthToken(
            user_id=owner.id,
            provider="google",
            access_token_ciphertext=b"not-a-real-ciphertext",
            scopes_granted=["calendar.readonly"],
        )
    )
    await db_session.commit()
    return diary


@pytest.fixture
async def swim_rule(db_session, scanning):
    return await _add_rule(db_session, scanning, SWIM)


class Queued:
    def __init__(self, ingest, evaluate, cancel):
        self.ingest, self.evaluate, self.cancel = ingest, evaluate, cancel


async def scan(db, diary, events, **patches) -> tuple[ScanRun, Queued]:
    """One scan whose calendar answers with *events*; what it queued is recorded."""
    await db.execute(
        update(ScanJob).where(ScanJob.diary_id == diary.id).values(next_scan_after=None)
    )
    await db.commit()

    async def fetch(calendar_id, *args, **kwargs):
        return [dict(event) for event in events], "token"

    extra = [patch(target, value) for target, value in patches.items()]
    with (
        patch("app.workers.token_refresh.ensure_fresh_access_token", AsyncMock(return_value="t")),
        patch("app.workers.calendar_sync._fetch_events", fetch),
        patch("app.workers.tasks.ingest_calendar_event.delay") as ingest,
        patch("app.workers.tasks.evaluate_rules_for_event.delay") as evaluate,
        patch("app.workers.tasks.cancel_calendar_event.delay") as cancel,
    ):
        for p in extra:
            p.start()
        try:
            await tasks._scan_diary(str(diary.id))
        finally:
            for p in extra:
                p.stop()
    run = (
        await db.execute(
            select(ScanRun)
            .where(ScanRun.diary_id == diary.id)
            .order_by(ScanRun.created_at.desc())
            .limit(1)
        )
    ).scalar_one()
    return run, Queued(ingest, evaluate, cancel)


async def stored_ids(db, diary) -> set[str]:
    rows = await db.execute(select(Event.external_id).where(Event.diary_id == diary.id))
    return set(rows.scalars())


async def test_a_scan_counts_the_entry_from_an_event_it_just_read(db_session, scanning, swim_rule):
    run, queued = await scan(db_session, scanning, [_google(1, title="Swim")])
    assert run.entries_created == 1
    assert queued.ingest.call_count == 0
    assert queued.evaluate.call_count == 0


async def test_a_future_event_is_stored_by_the_scan(db_session, scanning):
    run, queued = await scan(db_session, scanning, [_google(-2)])
    assert queued.ingest.call_count == 0
    assert await stored_ids(db_session, scanning) == {"day--2"}
    assert run.events_calendar == 1


async def test_an_event_cancelled_in_the_same_read_is_never_drafted(
    db_session, scanning, swim_rule, drafts
):
    # Stored while it was still to come, so nothing was checked yet.
    await scan(db_session, scanning, [_google(-1, title="Swim", id_="x")])
    # Time passes: it is over, and not yet checked against the rules.
    await db_session.execute(
        update(Event)
        .where(Event.external_id == "x")
        .values(occurred_at=_ago(1) - timedelta(hours=1), ends_at=_ago(1))
    )
    await db_session.commit()
    run, queued = await scan(db_session, scanning, [{"id": "x", "status": "cancelled"}])
    assert "x" not in await stored_ids(db_session, scanning)
    assert run.entries_created == 0
    assert queued.cancel.call_count == 0
    assert drafts.delay.call_count == 0


async def test_a_failed_store_is_queued_and_the_rest_still_count(db_session, scanning, swim_rule):
    real = tasks._ingest_calendar_event

    async def ingest(event, *args, **kwargs):
        if event["id"] == "bad":
            raise RuntimeError("database went away")
        return await real(event, *args, **kwargs)

    run, queued = await scan(
        db_session,
        scanning,
        [_google(1, title="Swim", id_="bad"), _google(2, title="Swim", id_="good")],
        **{"app.workers.tasks._ingest_calendar_event": ingest},
    )
    assert [call.args[0]["id"] for call in queued.ingest.call_args_list] == ["bad"]
    assert run.entries_created == 1
    assert run.status == "success"


async def test_a_failed_cancel_is_queued(db_session, scanning):
    await scan(db_session, scanning, [_google(-1, id_="x")])
    run, queued = await scan(
        db_session,
        scanning,
        [{"id": "x", "status": "cancelled"}],
        **{
            "app.workers.tasks._cancel_calendar_event": AsyncMock(
                side_effect=RuntimeError("database went away")
            )
        },
    )
    queued.cancel.assert_called_once_with("x", str(scanning.id), calendar_id="primary")
    assert run.status == "success"
