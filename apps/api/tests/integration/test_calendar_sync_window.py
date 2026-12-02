"""Scan options' past/future days fetch that window without touching the sync token (TR-4)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.models import ScanJob


@pytest.fixture(autouse=True)
def wire_worker_db(db_url):
    import app.core.database as db_module

    engine = create_async_engine(db_url, echo=False, pool_pre_ping=True)
    factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    original_engine = db_module._engine
    original_factory = db_module._session_factory
    db_module._engine = engine
    db_module._session_factory = factory
    yield
    db_module._engine = original_engine
    db_module._session_factory = original_factory


async def _diary_with_token(db_session):
    from tests.fixtures.factories import make_diary, make_user

    user = await make_user(db_session)
    diary = await make_diary(db_session, user)
    job = (
        await db_session.execute(select(ScanJob).where(ScanJob.diary_id == diary.id))
    ).scalar_one()
    job.last_calendar_cursor = "tok-1"
    await db_session.commit()
    return diary


async def _cursor(db_session, diary_id):
    job = (
        await db_session.execute(
            select(ScanJob)
            .where(ScanJob.diary_id == diary_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    return job.last_calendar_cursor


async def test_window_ignores_and_keeps_sync_token(client, db_session):
    from app.workers.calendar_sync import sync_calendar

    diary = await _diary_with_token(db_session)
    fetch = AsyncMock(return_value=([], "tok-2"))
    with patch("app.workers.calendar_sync._fetch_events", fetch):
        await sync_calendar(diary.id, "at", "UTC", past_days=30)

    args, kwargs = fetch.call_args
    assert args[1] is None
    expected = datetime.now(tz=UTC) - timedelta(days=30)
    assert abs(kwargs["time_min"] - expected) < timedelta(minutes=1)
    assert await _cursor(db_session, diary.id) == "tok-1"


async def test_no_window_uses_sync_token(client, db_session):
    from app.workers.calendar_sync import sync_calendar

    diary = await _diary_with_token(db_session)
    fetch = AsyncMock(return_value=([], "tok-2"))
    with patch("app.workers.calendar_sync._fetch_events", fetch):
        await sync_calendar(diary.id, "at", "UTC")

    assert fetch.call_args.args[1] == "tok-1"
    assert await _cursor(db_session, diary.id) == "tok-2"


async def test_a_first_scan_hands_over_the_newest_event_first(client, db_session):
    """Google returns oldest first; on Free the month's AI drafts go to the newest."""
    from app.workers.calendar_sync import sync_calendar
    from tests.fixtures.factories import make_diary, make_user

    diary = await make_diary(db_session, await make_user(db_session))
    now = datetime.now(tz=UTC)
    events = [
        {"id": "40", "start": {"dateTime": (now - timedelta(days=40)).isoformat()}},
        {"id": "20", "start": {"date": (now - timedelta(days=20)).date().isoformat()}},
        {"id": "10", "start": {"dateTime": (now - timedelta(days=10)).isoformat()}},
    ]
    with (
        patch("app.workers.calendar_sync._fetch_events", AsyncMock(return_value=(events, "t"))),
        patch("app.workers.tasks.ingest_calendar_event.delay") as ingest,
    ):
        assert await sync_calendar(diary.id, "at", "UTC") == 3

    assert [call.args[0]["id"] for call in ingest.call_args_list] == ["10", "20", "40"]


SOCCER = {"op": "AND", "children": [{"field": "title", "op": "contains", "value": "Soccer"}]}


async def _hand_over_a_series(db_session, *, enabled):
    """A first scan of a weekly series; what it hands over, and the diary."""
    from app.models import AutoCreationRule
    from app.workers.calendar_sync import sync_calendar
    from tests.fixtures.factories import make_diary, make_user

    diary = await make_diary(db_session, await make_user(db_session), timezone="UTC")
    db_session.add(
        AutoCreationRule(
            diary_id=diary.id,
            name="Soccer",
            enabled=enabled,
            condition=SOCCER,
            options={"recurring": "per_series", "multi_day": "per_day"},
        )
    )
    await db_session.commit()
    now = datetime.now(tz=UTC)
    events = [
        {
            "id": str(days),
            "summary": "Soccer",
            "recurringEventId": "weekly",
            "start": {"dateTime": (now - timedelta(days=days)).isoformat()},
            "end": {"dateTime": (now - timedelta(days=days, hours=-1)).isoformat()},
        }
        for days in (10, 40, 20)
    ]
    with (
        patch("app.workers.calendar_sync._fetch_events", AsyncMock(return_value=(events, "t"))),
        patch("app.workers.tasks.ingest_calendar_event.delay") as ingest,
    ):
        await sync_calendar(diary.id, "at", "UTC")
    return diary, [call.args for call in ingest.call_args_list]


async def test_a_diary_with_a_per_series_rule_is_handed_over_oldest_first(client, db_session):
    """The series entry takes its date from the first event handled."""
    import uuid

    from app.models import Entry
    from app.workers.tasks import _evaluate_rules_for_event, _ingest_calendar_event

    diary, handed_over = await _hand_over_a_series(db_session, enabled=True)
    assert [event["id"] for event, *_ in handed_over] == ["40", "20", "10"]

    with (
        patch("app.workers.tasks.evaluate_rules_for_event.delay") as evaluate,
        patch("app.workers.tasks.generate_entry_draft"),
    ):
        for event, diary_id, timezone in handed_over:
            await _ingest_calendar_event(event, uuid.UUID(diary_id), timezone)
        for call in evaluate.call_args_list:
            await _evaluate_rules_for_event(*call.args)

    dates = (
        await db_session.execute(select(Entry.entry_date).where(Entry.diary_id == diary.id))
    ).scalars()
    assert list(dates) == [(datetime.now(tz=UTC) - timedelta(days=40)).date()]


async def test_a_per_series_rule_turned_off_does_not_change_the_order(client, db_session):
    _, handed_over = await _hand_over_a_series(db_session, enabled=False)
    assert [event["id"] for event, *_ in handed_over] == ["10", "20", "40"]
