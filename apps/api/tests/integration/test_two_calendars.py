"""A diary that reads more than one Google calendar: tokens and copies (row 56)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

import app.workers.tasks as tasks
from app.models import Diary, DiaryCalendarFilter, Entry, Event, ScanJob
from app.workers.calendar_sync import sync_calendar
from app.workers.twins import collapse
from tests.fixtures.factories import make_diary, make_user
from tests.integration.test_name_rule import name_condition
from tests.integration.test_name_rule_limit import _add_rule

FAMILY = "family@group.calendar.google.com"
# Taken once: the same meeting asked for twice must start at the same second.
NOW = datetime.now(tz=UTC).replace(microsecond=0)


@pytest.fixture(autouse=True)
def drafts(client):
    """Drafts are recorded, not queued."""
    with patch("app.workers.tasks.generate_entry_draft") as task:
        yield task


@pytest.fixture(autouse=True)
def redrafts(client):
    with patch("app.workers.tasks.queue_redraft", AsyncMock()) as queued:
        yield queued


@pytest.fixture
async def diary(db_session) -> Diary:
    """Reads its owner's main calendar and the family one; "swim" makes entries."""
    owner = await make_user(db_session, subscription_tier="plus")
    diary = await make_diary(db_session, owner=owner, timezone="UTC")
    for calendar_id in ("primary", FAMILY):
        db_session.add(DiaryCalendarFilter(diary_id=diary.id, google_calendar_id=calendar_id))
    await _add_rule(db_session, diary, name_condition("swim"))
    await db_session.commit()
    return diary


def meeting(id_="swim", *, ended_days_ago: float = 2, title="Swim class", **extra) -> dict:
    end = NOW - timedelta(days=ended_days_ago)
    return {
        "id": id_,
        "status": "confirmed",
        "summary": title,
        "iCalUID": f"{id_}@google.com",
        "start": {"dateTime": (end - timedelta(hours=1)).isoformat()},
        "end": {"dateTime": end.isoformat()},
        **extra,
    }


CANCELLED = {"id": "swim", "status": "cancelled"}


class Google:
    """Each calendar's answer to the next read, and the tokens it was asked with."""

    def __init__(self) -> None:
        self.asked: list[tuple[str, str | None]] = []
        self.round = 0

    async def read(self, diary: Diary, answers: dict[str, list[dict]]) -> None:
        self.round += 1

        async def fetch(calendar_id, sync_token, *args, **kwargs):
            self.asked.append((calendar_id, sync_token))
            events = [dict(e) for e in answers.get(calendar_id, [])]
            return events, f"{calendar_id}-{self.round}"

        with patch("app.workers.calendar_sync._fetch_events", fetch):
            await sync_calendar(diary.id, "at", "UTC")
        await tasks.evaluate_due_events(diary.id)


@pytest.fixture
def google() -> Google:
    return Google()


async def _events(db: AsyncSession, diary: Diary) -> dict[str, Event]:
    rows = await db.execute(
        select(Event).where(Event.diary_id == diary.id).execution_options(populate_existing=True)
    )
    return {event.calendar_id: event for event in rows.scalars()}


async def _entries(db: AsyncSession, diary: Diary) -> list[Entry]:
    rows = await db.execute(
        select(Entry).where(Entry.diary_id == diary.id).execution_options(populate_existing=True)
    )
    return list(rows.scalars())


class TestTokens:
    async def test_each_calendar_gets_its_own_token_back(self, db_session, diary, google):
        await google.read(diary, {})
        await google.read(diary, {})
        assert google.asked == [
            ("primary", None),
            (FAMILY, None),
            ("primary", "primary-1"),
            (FAMILY, f"{FAMILY}-1"),
        ]

    async def test_the_main_calendars_token_stays_where_the_release_before_looks(
        self, db_session, diary, google
    ):
        await google.read(diary, {})
        cursor = await db_session.scalar(
            select(ScanJob.last_calendar_cursor).where(ScanJob.diary_id == diary.id)
        )
        assert cursor == "primary-1"

    async def test_a_diary_nobody_chose_calendars_for_reads_the_main_one(
        self, db_session, google
    ):
        diary = await make_diary(db_session, await make_user(db_session))
        await db_session.execute(
            update(ScanJob).where(ScanJob.diary_id == diary.id).values(last_calendar_cursor="old")
        )
        await db_session.commit()
        await google.read(diary, {})
        assert google.asked == [("primary", "old")]

    @pytest.mark.parametrize("refusal", [400, 410])
    async def test_a_token_google_refuses_starts_the_calendar_again(self, refusal):
        """400: a token of another calendar or account. 410: an expired one."""
        from app.workers.calendar_sync import _fetch_events

        seen = []

        def answer(request: httpx.Request) -> httpx.Response:
            seen.append(request.url)
            if "syncToken" in request.url.params:
                return httpx.Response(refusal, json={})
            return httpx.Response(200, json={"items": [], "nextSyncToken": "new"})

        now = datetime.now(tz=UTC)
        real = httpx.AsyncClient
        with patch(
            "app.workers.calendar_sync.httpx.AsyncClient",
            lambda **kw: real(transport=httpx.MockTransport(answer)),
        ):
            events, token = await _fetch_events(
                "en.usa#holiday@group.v.calendar.google.com",
                "bad",
                {},
                time_min=now - timedelta(days=1),
                time_max=now,
            )
        assert (events, token) == ([], "new")
        # A "#" in the id must not cut the address short.
        assert all(b"en.usa%23holiday%40group" in url.raw_path for url in seen)
        assert all(url.raw_path.split(b"?")[0].endswith(b"/events") for url in seen)


class TestOneMeetingInTwoCalendars:
    BOTH = {
        "primary": [meeting(attendees=[{"email": "coach@example.com", "displayName": "Coach"}])],
        FAMILY: [meeting(guestsCanSeeOtherGuests=False)],
    }

    async def test_read_twice_it_is_one_entry_and_never_redrafted(
        self, db_session, diary, google, drafts, redrafts
    ):
        for _ in range(3):
            await google.read(diary, self.BOTH)
        [entry] = await _entries(db_session, diary)
        events = await _events(db_session, diary)
        assert {e.entry_id for e in events.values()} == {entry.id}
        assert len(events["primary"].payload["attendees"]) == 1
        assert events[FAMILY].payload["attendees"] == []
        assert drafts.delay.call_count == 1
        redrafts.assert_not_awaited()

    async def test_the_copy_that_says_the_most_stands_for_both(self, db_session, diary, google):
        await google.read(diary, self.BOTH)
        events = await _events(db_session, diary)
        assert collapse([events[FAMILY], events["primary"]]) == [events["primary"]]

    async def test_a_copy_without_its_title_never_stands_for_one_with(
        self, db_session, diary, google
    ):
        """Someone else's private event: Google sends when it is, not what it is."""
        hidden = {k: v for k, v in meeting().items() if k != "summary"}
        await google.read(diary, {"primary": [meeting()], FAMILY: [hidden]})
        events = await _events(db_session, diary)
        assert collapse([events[FAMILY], events["primary"]]) == [events["primary"]]

    async def test_taken_out_of_one_calendar_the_other_copy_keeps_the_entry(
        self, db_session, diary, google
    ):
        await google.read(diary, self.BOTH)
        await google.read(diary, {FAMILY: [CANCELLED]})
        [entry] = await _entries(db_session, diary)
        assert entry.deleted_at is None
        events = await _events(db_session, diary)
        assert set(events) == {"primary"}
        assert events["primary"].entry_id == entry.id

    @pytest.mark.parametrize("to", ["primary", FAMILY])
    async def test_moved_to_the_other_calendar_it_keeps_its_entry(
        self, db_session, diary, google, to
    ):
        """Google reports the move as a cancellation in one calendar, a new event in the other."""
        came_from = FAMILY if to == "primary" else "primary"
        await google.read(diary, {came_from: [meeting()]})
        [entry] = await _entries(db_session, diary)
        entry.status = "published"
        await db_session.commit()

        await google.read(diary, {came_from: [CANCELLED], to: [meeting()]})
        assert [e.id for e in await _entries(db_session, diary)] == [entry.id]
        events = await _events(db_session, diary)
        assert set(events) == {to}
        assert events[to].entry_id == entry.id

    async def test_moved_an_untouched_draft_is_not_thrown_away(self, db_session, diary, google):
        await google.read(diary, {"primary": [meeting()]})
        await google.read(diary, {"primary": [CANCELLED], FAMILY: [meeting()]})
        [entry] = await _entries(db_session, diary)
        assert entry.deleted_at is None

    async def test_an_event_that_cant_be_stored_is_queued_with_its_calendar(
        self, db_session, diary, google
    ):
        with (
            patch("app.workers.tasks._ingest_calendar_event", AsyncMock(side_effect=RuntimeError)),
            patch("app.workers.tasks._cancel_calendar_event", AsyncMock(side_effect=RuntimeError)),
            patch("app.workers.tasks.ingest_calendar_event.delay") as ingest,
            patch("app.workers.tasks.cancel_calendar_event.delay") as cancel,
        ):
            await google.read(diary, {FAMILY: [meeting(), {**CANCELLED, "id": "gone"}]})
        assert ingest.call_args.kwargs == {"calendar_id": FAMILY}
        cancel.assert_called_once_with("gone", str(diary.id), calendar_id=FAMILY)
