"""The name rule makes at most 5 drafts from past events, 3 on Free (row 79)."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import app.workers.tasks as tasks
from app.core.dependencies import get_redis
from app.models import (
    AutoCreationRule,
    Diary,
    DiaryCalendarFilter,
    Entry,
    Event,
    OAuthToken,
    ScanJob,
    ScanRun,
    User,
)
from app.services.name_rule import sync_name_rule
from app.workers.calendar_sync import CalendarSync
from app.workers.name_picks import pick_past_matches, run_past_picks
from tests.fixtures.factories import make_diary, make_entry, make_user
from tests.integration.sharing_helpers import register
from tests.integration.test_name_rule import OPTIONS, name_condition
from tests.integration.test_name_rule_limit import (
    ANYTHING,
    SCANNED,
    _add_event,
    _add_rule,
    _ago,
    _entry_count,
    _failing,
    _has_entry,
    _matched_rules,
    _stored,
)


@pytest.fixture(autouse=True)
def drafts(client):
    """Drafts are recorded, not queued."""
    with patch("app.workers.tasks.generate_entry_draft") as task:
        yield task


@pytest.fixture
async def diary(db_session) -> Diary:
    owner = await make_user(db_session, subscription_tier="plus")
    return await make_diary(db_session, owner=owner, timezone="UTC")


async def _name_rule(db, diary, **extra) -> AutoCreationRule:
    return await _add_rule(db, diary, name_condition("Emma"), source="auto_name", **extra)


async def _chosen(db, diary, *events, until=1.0) -> AutoCreationRule:
    """A name rule that chose these past events, *until* days ago."""
    return await _name_rule(
        db, diary, past_until=_ago(until), past_picks=[str(e.id) for e in events]
    )


class TestPastEvents:
    async def test_before_the_choice_a_past_match_is_left_alone(self, db_session, diary):
        await _name_rule(db_session, diary)
        event = await _add_event(db_session, diary, 3)
        assert await tasks.evaluate_due_events(diary.id) == set()
        stored = await _stored(db_session, event)
        assert stored.entry_id is None
        assert stored.rules_evaluated_at is not None

    @pytest.mark.parametrize("days", [3, 31])  # 31: chosen, then made after the 30 days
    async def test_a_pick_is_drafted(self, db_session, diary, days):
        event = await _add_event(db_session, diary, days)
        rule = await _chosen(db_session, diary, event)
        await tasks.evaluate_due_events(diary.id)
        assert await _matched_rules(db_session, event) == {rule.id}

    async def test_another_past_match_is_not(self, db_session, diary):
        await _chosen(db_session, diary)
        event = await _add_event(db_session, diary, 3)
        await tasks.evaluate_due_events(diary.id)
        assert not await _has_entry(db_session, event)

    async def test_an_event_after_the_choice_is_drafted(self, db_session, diary):
        rule = await _chosen(db_session, diary)
        event = await _add_event(db_session, diary, 0.1)
        await tasks.evaluate_due_events(diary.id)
        assert await _matched_rules(db_session, event) == {rule.id}

    async def test_the_end_decides_not_the_start(self, db_session, diary):
        await _chosen(db_session, diary)
        event = await _add_event(db_session, diary, 0.1, occurred_at=_ago(2))
        await tasks.evaluate_due_events(diary.id)
        assert await _has_entry(db_session, event)

    def test_ending_at_the_choice_is_past(self):
        from app.workers.rules import name_rule_may_take

        now = datetime.now(tz=UTC)
        rule = SimpleNamespace(past_until=now, past_picks=[])
        for over, may in ((now, False), (now + timedelta(microseconds=1), True)):
            for ends_at, occurred_at in ((over, None), (None, over)):
                event = SimpleNamespace(id=uuid.uuid4(), ends_at=ends_at, occurred_at=occurred_at)
                assert name_rule_may_take(rule, event, now) is may

    async def test_an_owners_rule_still_takes_a_past_match(self, db_session, diary):
        await _name_rule(db_session, diary)
        mine = await _add_rule(db_session, diary, ANYTHING)
        event = await _add_event(db_session, diary, 3)
        await tasks.evaluate_due_events(diary.id)
        assert await _matched_rules(db_session, event) == {mine.id}

    async def test_applying_the_name_rule_takes_every_past_match(self, db_session, diary):
        rule = await _name_rule(db_session, diary)
        events = [
            await _add_event(db_session, diary, day, rules_evaluated_at=_ago(0.1))
            for day in range(1, 8)
        ]
        await tasks._apply_rule_backfill(str(rule.id), 30)
        assert [await _has_entry(db_session, e) for e in events] == [True] * 7

    async def test_applying_an_owners_rule_does_not_lift_it(self, db_session, diary):
        await _name_rule(db_session, diary)
        mine = await _add_rule(db_session, diary, name_condition("soccer"))
        event = await _add_event(db_session, diary, 3)
        await tasks._apply_rule_backfill(str(mine.id), 30)
        assert not await _has_entry(db_session, event)

    async def test_a_backfill_takes_every_match_in_its_dates(self, db_session, diary):
        await _name_rule(db_session, diary)
        inside = [await _add_event(db_session, diary, day) for day in range(2, 10)]
        outside = await _add_event(db_session, diary, 20)
        await tasks.sweep_due_events(diary.id, name_dates=(_ago(12), _ago(1)))
        assert [await _has_entry(db_session, e) for e in inside] == [True] * 8
        assert not await _has_entry(db_session, outside)

    async def test_the_rule_is_locked_before_the_event(self, db_session, diary, db_engine):
        rule = await _name_rule(db_session, diary)
        event = await _add_event(db_session, diary, 3)
        session = async_sessionmaker(db_engine, class_=AsyncSession)
        async with session() as holder, session() as other:
            await holder.execute(
                select(AutoCreationRule)
                .where(AutoCreationRule.id == rule.id)
                .with_for_update(key_share=True)
            )
            run = asyncio.create_task(tasks._evaluate_rules_for_event(str(event.id), str(diary.id)))
            await asyncio.sleep(0.5)
            assert not run.done()
            await other.execute(  # raises if the evaluation holds the event
                select(Event).where(Event.id == event.id).with_for_update(nowait=True)
            )
            await other.rollback()
            await holder.rollback()
            await run
        assert (await _stored(db_session, event)).rules_evaluated_at is not None


async def _matches(db, diary, days=range(1, 31), *, checked=0.5, **extra) -> dict[int, Event]:
    """Matching events that ended these many days ago, already checked by the rules."""
    await db.commit()  # created_at is when the transaction began: begin one now
    return {
        day: await _add_event(
            db, diary, day, rules_evaluated_at=None if checked is None else _ago(checked), **extra
        )
        for day in days
    }


async def _drafted_days(db, events: dict[int, Event]) -> list[int]:
    return [day for day, event in events.items() if await _has_entry(db, event)]


async def _choose(diary, *, synced=True) -> set[uuid.UUID]:
    """What the end of a scan does; returns the events it failed on."""
    await pick_past_matches(diary.id, synced=synced)
    return (await run_past_picks(diary.id)).failed


async def _rule(db, rule) -> AutoCreationRule:
    return (
        await db.execute(
            select(AutoCreationRule)
            .where(AutoCreationRule.id == rule.id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()


class TestChoosing:
    async def test_thirty_matches_give_the_newest_five(self, db_session, diary):
        rule = await _name_rule(db_session, diary)
        # 29 at most: the 30th day's own limit is another test's.
        events = await _matches(db_session, diary, range(1, 30))
        await _choose(diary)
        assert await _drafted_days(db_session, events) == [1, 2, 3, 4, 5]
        stored = await _rule(db_session, rule)
        assert stored.past_picks == [str(events[day].id) for day in range(1, 6)]
        assert abs(datetime.now(tz=UTC) - stored.past_until) < timedelta(minutes=1)

    async def test_the_newest_five_in_an_oldest_first_diary(self, db_session, diary, drafts):
        await _name_rule(db_session, diary)
        series = await _add_rule(db_session, diary, name_condition("soccer"))
        series.options = {**OPTIONS, "recurring": "per_series"}
        await db_session.commit()
        events = await _matches(db_session, diary, range(1, 12))
        await _choose(diary)
        assert await _drafted_days(db_session, events) == [1, 2, 3, 4, 5]

    async def test_events_not_matching_are_not_chosen(self, db_session, diary):
        rule = await _name_rule(db_session, diary)
        await _matches(db_session, diary, range(1, 4), title="Dentist")
        events = await _matches(db_session, diary, (7, 9))
        await _choose(diary)
        assert await _drafted_days(db_session, events) == [7, 9]
        assert len((await _rule(db_session, rule)).past_picks) == 2

    async def test_older_than_30_days_or_not_over_is_not_chosen(self, db_session, diary):
        await _name_rule(db_session, diary)
        events = await _matches(db_session, diary, (31, -1, 3))
        await _choose(diary)
        assert await _drafted_days(db_session, events) == [3]

    async def test_another_diarys_events_are_not_chosen(self, db_session, diary):
        await _name_rule(db_session, diary)
        other = await make_diary(db_session, owner=await make_user(db_session), name="Other")
        events = await _matches(db_session, other, (2, 3))
        await _choose(diary)
        assert await _drafted_days(db_session, events) == []

    async def test_choosing_again_adds_none(self, db_session, diary):
        await _name_rule(db_session, diary)
        events = await _matches(db_session, diary, range(1, 12))
        for _ in range(3):
            await _choose(diary)
        assert await _drafted_days(db_session, events) == [1, 2, 3, 4, 5]

    async def test_choices_at_once_give_five(self, db_session, diary):
        await _name_rule(db_session, diary)
        events = await _matches(db_session, diary, range(1, 12))
        await asyncio.gather(*(_choose(diary) for _ in range(4)))
        assert await _drafted_days(db_session, events) == [1, 2, 3, 4, 5]
        assert await _entry_count(db_session, diary) == 5

    async def test_events_being_checked_meanwhile_change_nothing(self, db_session, diary):
        await _name_rule(db_session, diary)
        events = await _matches(db_session, diary, range(1, 12), checked=None)
        await asyncio.gather(
            _choose(diary),
            *(tasks._evaluate_rules_for_event(str(e.id), str(diary.id)) for e in events.values()),
        )
        await tasks.evaluate_due_events(diary.id)
        assert await _drafted_days(db_session, events) == [1, 2, 3, 4, 5]
        assert await _entry_count(db_session, diary) == 5

    async def test_choosing_sees_a_choice_made_while_it_waited(
        self, db_session, diary, db_engine
    ):
        """It locks the rule before it reads what was chosen."""
        rule = await _name_rule(db_session, diary)
        events = await _matches(db_session, diary, range(1, 8))
        async with async_sessionmaker(db_engine, class_=AsyncSession)() as other:
            await other.execute(
                update(AutoCreationRule)
                .where(AutoCreationRule.id == rule.id)
                .values(past_until=datetime.now(tz=UTC), past_picks=[str(events[7].id)])
            )
            choice = asyncio.create_task(_choose(diary))
            await asyncio.sleep(0.5)
            assert not choice.done()
            await other.commit()
            await choice
        assert (await _rule(db_session, rule)).past_picks == [str(events[7].id)]
        assert await _drafted_days(db_session, events) == []

    async def test_a_failed_pick_is_made_by_the_next_sweep(self, db_session, diary):
        await _name_rule(db_session, diary)
        events = await _matches(db_session, diary, range(1, 12))
        with _failing(events[1]):
            assert await _choose(diary) == {events[1].id}
        assert await _drafted_days(db_session, events) == [2, 3, 4, 5]
        await tasks.evaluate_due_events(diary.id)
        await _choose(diary)
        assert await _drafted_days(db_session, events) == [1, 2, 3, 4, 5]

    async def test_an_event_that_failed_before_the_choice_is_chosen(self, db_session, diary):
        await _name_rule(db_session, diary)
        events = await _matches(db_session, diary, range(1, 12), checked=None)
        with _failing(events[1]):
            await tasks.evaluate_due_events(diary.id)
            await _choose(diary)
        await tasks.evaluate_due_events(diary.id)
        assert await _drafted_days(db_session, events) == [1, 2, 3, 4, 5]

    async def test_a_crash_after_choosing_is_finished_by_the_next_sweep(self, db_session, diary):
        await _name_rule(db_session, diary)
        events = await _matches(db_session, diary, range(1, 12))
        await pick_past_matches(diary.id, synced=True)
        assert await _drafted_days(db_session, events) == []
        await tasks.evaluate_due_events(diary.id)
        assert await _drafted_days(db_session, events) == [1, 2, 3, 4, 5]

    async def test_an_event_an_owners_rule_took_uses_no_spot(self, db_session, diary):
        await _name_rule(db_session, diary)
        entry = await make_entry(db_session, diary)
        taken = await _matches(db_session, diary, (1, 3), entry=entry)
        events = await _matches(db_session, diary, (2, 4, 5, 6, 7, 8))
        await _choose(diary)
        assert await _drafted_days(db_session, events) == [2, 4, 5, 6, 7]
        assert await _drafted_days(db_session, taken) == [1, 3]

    async def test_a_deleted_diary_chooses_nothing(self, db_session, diary):
        rule = await _name_rule(db_session, diary)
        await _matches(db_session, diary, (2,))
        diary.deleted_at = datetime.now(tz=UTC)
        await db_session.commit()
        await _choose(diary)
        assert (await _rule(db_session, rule)).past_until is None

    async def test_without_a_name_rule_nothing_happens(self, db_session, diary):
        await _add_rule(db_session, diary, name_condition("soccer"))
        await _matches(db_session, diary, (2,))
        await _choose(diary)
        assert await _entry_count(db_session, diary) == 0

    async def test_a_diary_scanned_long_ago_gets_nothing_more(self, db_session, diary):
        await _name_rule(db_session, diary, **SCANNED)
        events = await _matches(db_session, diary, (2, 3))
        await _choose(diary)
        assert await _drafted_days(db_session, events) == []


class TestPlans:
    """Free gets 3: its month has 5 AI drafts, and a first scan must leave some."""

    @pytest.fixture
    async def set_plan(self, db_session, diary):
        async def _set(tier):
            owner = await db_session.get(User, diary.owner_user_id)
            owner.subscription_tier = tier
            await db_session.commit()

        return _set

    @pytest.mark.parametrize(("tier", "made"), [("free", 3), ("plus", 5), ("family", 5)])
    async def test_how_many_each_plan_gets(self, db_session, diary, set_plan, tier, made):
        await set_plan(tier)
        await _name_rule(db_session, diary)
        events = await _matches(db_session, diary, range(1, 12))
        await _choose(diary)
        assert await _drafted_days(db_session, events) == list(range(1, made + 1))

    async def test_an_upgrade_opens_spots_for_past_events_stored_since(
        self, db_session, diary, set_plan
    ):
        await set_plan("free")
        await _name_rule(db_session, diary)
        events = await _matches(db_session, diary, range(1, 12))
        await _choose(diary)
        await set_plan("plus")
        await _choose(diary)
        assert await _drafted_days(db_session, events) == [1, 2, 3]  # the skipped stay skipped
        late = await _matches(db_session, diary, (15, 16, 17))
        await _choose(diary)
        assert await _drafted_days(db_session, late) == [15, 16]

    async def test_a_downgrade_takes_nothing_away_and_adds_nothing(
        self, db_session, diary, set_plan
    ):
        await set_plan("plus")
        await _name_rule(db_session, diary)
        events = await _matches(db_session, diary, range(1, 5))
        await _choose(diary)
        await set_plan("free")
        late = await _matches(db_session, diary, (9,))
        await _choose(diary)
        assert await _drafted_days(db_session, events | late) == [1, 2, 3, 4]


class TestWhetherToChoose:
    async def test_no_choice_when_the_calendar_was_not_read(self, db_session, diary):
        rule = await _name_rule(db_session, diary)
        await _choose(diary, synced=False)
        assert (await _rule(db_session, rule)).past_until is None

    async def test_stored_matches_are_chosen_even_so(self, db_session, diary):
        await _name_rule(db_session, diary)
        events = await _matches(db_session, diary, range(1, 8))
        await _choose(diary, synced=False)
        assert await _drafted_days(db_session, events) == [1, 2, 3, 4, 5]

    async def test_a_read_calendar_with_no_matches_is_a_choice(self, db_session, diary):
        rule = await _name_rule(db_session, diary)
        await _choose(diary)
        stored = await _rule(db_session, rule)
        assert stored.past_until is not None
        assert stored.past_picks == []

    async def test_a_rule_turned_off_chooses_none(self, db_session, diary):
        rule = await _name_rule(db_session, diary, enabled=False)
        events = await _matches(db_session, diary, (2, 3))
        await _choose(diary, synced=False)
        assert (await _rule(db_session, rule)).past_until is None
        await _choose(diary)
        stored = await _rule(db_session, rule)
        assert stored.past_until is not None
        assert stored.past_picks == []
        stored.enabled = True
        await db_session.commit()
        await _choose(diary)
        assert await _drafted_days(db_session, events) == []


class TestFreeSpots:
    """Fewer than 5 were chosen, and past events turn up later."""

    async def test_a_late_past_event_takes_a_free_spot(self, db_session, diary):
        await _name_rule(db_session, diary)
        events = await _matches(db_session, diary, (4, 9))
        await _choose(diary)
        late = await _matches(db_session, diary, (6,))
        await _choose(diary)
        assert await _drafted_days(db_session, events | late) == [4, 9, 6]

    async def test_with_five_chosen_it_does_not(self, db_session, diary):
        await _name_rule(db_session, diary)
        await _matches(db_session, diary, range(4, 12))
        await _choose(diary)
        late = await _matches(db_session, diary, (2,))
        await _choose(diary)
        assert await _drafted_days(db_session, late) == []

    async def test_free_spots_go_to_the_newest(self, db_session, diary):
        await _name_rule(db_session, diary)
        await _matches(db_session, diary, (10, 11, 12))
        await _choose(diary)
        late = await _matches(db_session, diary, (9, 2, 20, 5))
        await _choose(diary)
        assert await _drafted_days(db_session, late) == [2, 5]

    async def test_a_deleted_draft_frees_no_spot(self, db_session, diary):
        await _name_rule(db_session, diary)
        events = await _matches(db_session, diary, range(1, 7))
        await _choose(diary)
        entry = await db_session.get(Entry, (await _stored(db_session, events[1])).entry_id)
        entry.deleted_at = datetime.now(tz=UTC)
        await db_session.commit()
        late = await _matches(db_session, diary, (8,))
        await _choose(diary)
        assert await _drafted_days(db_session, events | late) == [1, 2, 3, 4, 5]
        assert await _entry_count(db_session, diary) == 5

    async def test_an_event_already_there_at_the_choice_never_takes_one(self, db_session, diary):
        """A choice of "none" (the rule was off) stays none for what was there."""
        events = await _matches(db_session, diary, (4, 9))
        await _name_rule(db_session, diary, past_until=datetime.now(tz=UTC), past_picks=[])
        await _choose(diary)
        assert await _drafted_days(db_session, events) == []


async def test_skipped_matches_are_in_the_event_picker(client, db_session):
    auth = await register(client, f"cap-{uuid.uuid4().hex[:8]}@example.com")
    r = await client.post(
        "/v1/diaries", json={"name": "D", "timezone": "UTC", "subject_name": "Emma"}, headers=auth
    )
    diary = await db_session.get(Diary, uuid.UUID(r.json()["id"]))
    events = await _matches(db_session, diary, range(1, 30))
    await _choose(diary)

    r = await client.get(f"/v1/diaries/{diary.id}/calendar-events", headers=auth)
    assert {e["id"] for e in r.json()} == {str(events[day].id) for day in range(4, 30)}
    r = await client.post(
        f"/v1/diaries/{diary.id}/entries/from-event",
        json={"event_id": str(events[4].id)},
        headers=auth,
    )
    assert r.status_code == 201, r.text
    assert await _drafted_days(db_session, events) == [1, 2, 3, 4]  # 3 on Free, and that one


def _google(day: float, *, title="Emma swims", id_=None, **extra) -> dict:
    """An hour-long event as Google sends it, that ended this many days ago."""
    return {
        "id": id_ or f"day-{day}",
        "summary": title,
        "start": {"dateTime": (_ago(day) - timedelta(hours=1)).isoformat()},
        "end": {"dateTime": _ago(day).isoformat()},
        **extra,
    }


class _Queue:
    """Jobs the scan queued, run by hand, as a worker would later."""

    def __init__(self, ingest, evaluate, stored):
        self.ingest, self.evaluate, self.stored_by_scan = ingest, evaluate, stored

    async def run(self):
        for call in self.ingest.call_args_list:
            event, diary_id, timezone = call.args
            with patch("app.workers.tasks.evaluate_rules_for_event.delay", self.evaluate):
                await tasks._ingest_calendar_event(dict(event), uuid.UUID(diary_id), timezone)
        for call in self.evaluate.call_args_list:
            await tasks._evaluate_rules_for_event(*call.args)

    @property
    def event_ids(self) -> list[str]:
        """Events queued: only ones the scan failed to store (row 31)."""
        return [call.args[0]["id"] for call in self.ingest.call_args_list]

    @property
    def stored_ids(self) -> list[str]:
        """Events the scan stored itself, in order."""
        return [call.args[0]["id"] for call in self.stored_by_scan.call_args_list]


class TestScan:
    @pytest.fixture
    async def scanning(self, db_session, diary) -> Diary:
        db_session.add(
            OAuthToken(
                user_id=diary.owner_user_id,
                provider="google",
                access_token_ciphertext=b"not-a-real-ciphertext",
                scopes_granted=["calendar.readonly"],
            )
        )
        await db_session.commit()
        return diary

    async def _scan(self, db, diary, answer, **window) -> tuple[ScanRun, _Queue]:
        """One scan, whose calendars answer with these events, or raise."""
        await db.execute(
            update(ScanJob).where(ScanJob.diary_id == diary.id).values(next_scan_after=None)
        )
        await db.commit()

        async def fetch(calendar_id, *args, **kwargs):
            result = answer[calendar_id] if isinstance(answer, dict) else answer
            if isinstance(result, Exception):
                raise result
            return [dict(event) for event in result], "token"

        with (
            patch(
                "app.workers.token_refresh.ensure_fresh_access_token", AsyncMock(return_value="t")
            ),
            patch("app.workers.calendar_sync._fetch_events", fetch),
            patch("app.workers.tasks.ingest_calendar_event.delay") as ingest,
            patch("app.workers.tasks.evaluate_rules_for_event.delay") as evaluate,
            patch(
                "app.workers.tasks._ingest_calendar_event",
                AsyncMock(side_effect=tasks._ingest_calendar_event),
            ) as stored,
        ):
            await tasks._scan_diary(str(diary.id), **window)
        run = (
            await db.execute(
                select(ScanRun)
                .where(ScanRun.diary_id == diary.id)
                .order_by(ScanRun.created_at.desc())
                .limit(1)
            )
        ).scalar_one()
        return run, _Queue(ingest, evaluate, stored)

    async def _drafted(self, db, diary) -> set[str]:
        rows = await db.execute(
            select(Event.external_id).where(
                Event.diary_id == diary.id, Event.entry_id.is_not(None)
            )
        )
        return set(rows.scalars())

    NEWEST = {f"day-{day}" for day in range(1, 6)}

    async def test_a_first_scan_of_thirty_matches_drafts_the_newest_five(
        self, db_session, scanning, drafts
    ):
        await _name_rule(db_session, scanning)
        # As Google sends them: oldest first, with the future too.
        run, queue = await self._scan(
            db_session, scanning, [_google(day) for day in (*range(30, 0, -1), *range(-1, -6, -1))]
        )
        assert await self._drafted(db_session, scanning) == self.NEWEST
        assert run.entries_created == 5
        assert run.status == "success"
        assert drafts.delay.call_count == 5
        # The future is stored by the scan too, not queued (row 31).
        assert queue.event_ids == []
        assert {f"day-{day}" for day in range(-5, 0)} <= set(queue.stored_ids)

    async def test_a_second_scan_adds_none(self, db_session, scanning):
        await _name_rule(db_session, scanning)
        events = [_google(day) for day in range(1, 30)]
        await self._scan(db_session, scanning, events)
        run, queue = await self._scan(db_session, scanning, events)
        await queue.run()
        await self._scan(db_session, scanning, [])
        assert run.entries_created == 0
        assert await self._drafted(db_session, scanning) == self.NEWEST

    async def test_a_match_after_the_first_scan_is_drafted(self, db_session, scanning):
        await _name_rule(db_session, scanning)
        await self._scan(db_session, scanning, [_google(day) for day in range(1, 9)])
        await db_session.execute(
            update(AutoCreationRule)
            .where(AutoCreationRule.diary_id == scanning.id)
            .values(past_until=_ago(0.5))
        )
        await db_session.commit()
        run, queue = await self._scan(db_session, scanning, [_google(0.1, id_="soon")])
        assert queue.event_ids == []
        assert run.entries_created == 1
        assert await self._drafted(db_session, scanning) == self.NEWEST | {"soon"}

    async def _turn_on(self, db, diary):
        await db.execute(
            update(AutoCreationRule)
            .where(AutoCreationRule.diary_id == diary.id)
            .values(enabled=True)
        )
        await db.commit()

    async def test_made_off_and_turned_on_after_the_first_scan(self, db_session, scanning):
        """The past stays out; what ends after that scan is drafted."""
        rule = await _name_rule(db_session, scanning, enabled=False)
        events = [_google(day) for day in range(1, 11)]
        await self._scan(db_session, scanning, events)
        assert await self._drafted(db_session, scanning) == set()

        await self._turn_on(db_session, scanning)
        _, queue = await self._scan(db_session, scanning, events)
        await queue.run()
        assert await self._drafted(db_session, scanning) == set()

        await db_session.refresh(rule)
        assert rule.past_picks == []
        rule.past_until = _ago(0.5)  # as if the first scan was half a day ago
        await db_session.execute(
            update(Event).where(Event.diary_id == scanning.id).values(created_at=_ago(0.6))
        )
        await db_session.commit()
        _, queue = await self._scan(db_session, scanning, [_google(0.1, id_="soon")])
        await queue.run()
        assert await self._drafted(db_session, scanning) == {"soon"}

        # Past events put in the calendar later still take the free spots (row 79).
        late = [_google(day, id_=f"late-{day}") for day in range(11, 18)]
        _, queue = await self._scan(db_session, scanning, late)
        await queue.run()
        await self._scan(db_session, scanning, [])
        assert await self._drafted(db_session, scanning) == {
            "soon", *(f"late-{day}" for day in range(11, 16))
        }

    async def test_made_off_and_turned_on_before_the_first_scan(self, db_session, scanning):
        await _name_rule(db_session, scanning, enabled=False)
        await self._turn_on(db_session, scanning)
        await self._scan(db_session, scanning, [_google(day) for day in range(1, 11)])
        assert await self._drafted(db_session, scanning) == self.NEWEST

    async def test_the_newest_five_across_two_calendars(self, db_session, scanning):
        await _name_rule(db_session, scanning)
        for calendar_id in ("one", "two"):
            db_session.add(
                DiaryCalendarFilter(
                    diary_id=scanning.id, google_calendar_id=calendar_id, enabled=True
                )
            )
        await db_session.commit()
        await self._scan(
            db_session,
            scanning,
            {
                "one": [_google(day) for day in range(4, 20)],
                "two": [_google(day) for day in range(1, 4)],
            },
        )
        assert await self._drafted(db_session, scanning) == self.NEWEST

    async def test_a_calendar_that_fails_first_then_works(self, db_session, scanning):
        rule = await _name_rule(db_session, scanning)
        run, _ = await self._scan(db_session, scanning, ConnectionError("down"))
        assert run.status == "partial"
        assert (await _rule(db_session, rule)).past_until is None
        await self._scan(db_session, scanning, [_google(day) for day in range(1, 30)])
        assert await self._drafted(db_session, scanning) == self.NEWEST

    async def test_past_days_3_then_a_normal_scan(self, db_session, scanning):
        await _name_rule(db_session, scanning)
        await self._scan(
            db_session, scanning, [_google(day) for day in (1, 2, 2.5)], past_days=3
        )
        _, queue = await self._scan(
            db_session, scanning, [_google(day) for day in (1, 2, 2.5, *range(4, 30))]
        )
        await queue.run()
        await self._scan(db_session, scanning, [])  # the jobs may finish after their scan
        assert await self._drafted(db_session, scanning) == {
            "day-1", "day-2", "day-2.5", "day-4", "day-5",
        }  # fmt: skip

    @pytest.mark.parametrize("oldest_first", [False, True])
    async def test_free_spots_wait_until_the_scans_events_are_stored(
        self, db_session, scanning, oldest_first
    ):
        await _name_rule(db_session, scanning)
        series = await _add_rule(db_session, scanning, name_condition("soccer"))
        if oldest_first:
            series.options = {**OPTIONS, "recurring": "per_series"}
        await db_session.commit()
        await self._scan(db_session, scanning, [], past_days=1)
        _, queue = await self._scan(db_session, scanning, [_google(d) for d in range(1, 20)])
        assert queue.event_ids == []
        assert await self._drafted(db_session, scanning) == self.NEWEST

    async def test_a_name_saved_while_the_calendar_is_read_is_left_to_its_look_back(
        self, db_session, scanning
    ):
        rule = await _name_rule(db_session, scanning, **SCANNED)

        async def saved_meanwhile(*args, **kwargs):
            await db_session.execute(
                update(AutoCreationRule)
                .where(AutoCreationRule.id == rule.id)
                .values(past_until=None, past_picks=None)
            )
            await db_session.commit()
            return CalendarSync(read=frozenset({"primary"}))

        with patch("app.workers.calendar_sync.sync_calendar", saved_meanwhile):
            await self._scan(db_session, scanning, [])
        assert (await _rule(db_session, rule)).past_until is None
        await self._scan(db_session, scanning, [_google(d) for d in range(1, 20)])
        assert await self._drafted(db_session, scanning) == self.NEWEST

    async def test_one_event_that_cant_be_stored_is_queued(self, db_session, scanning):
        await _name_rule(db_session, scanning)
        real = tasks._ingest_calendar_event

        async def ingest(event, *args, **kwargs):
            if event["id"] == "day-2":
                raise RuntimeError("Emma swims")
            return await real(event, *args, **kwargs)

        with (
            patch("app.workers.tasks._ingest_calendar_event", ingest),
            patch("app.workers.calendar_sync.log") as log,
        ):
            run, queue = await self._scan(
                db_session, scanning, [_google(day) for day in range(1, 4)]
            )
        assert queue.event_ids == ["day-2"]
        assert run.status == "success"
        log.warning.assert_called_once_with(
            "calendar_event_store_failed", event_id="day-2", error_class="RuntimeError"
        )
        await queue.run()
        await self._scan(db_session, scanning, [])
        assert await self._drafted(db_session, scanning) == {"day-1", "day-2", "day-3"}

    async def test_an_owners_rule_is_not_limited(self, db_session, scanning):
        await _name_rule(db_session, scanning)
        await _add_rule(db_session, scanning, name_condition("soccer"))
        run, _ = await self._scan(
            db_session,
            scanning,
            [_google(day, title="soccer", id_=f"soccer-{day}") for day in range(1, 30)]
            + [_google(day) for day in range(1, 30)],
        )
        drafted = await self._drafted(db_session, scanning)
        assert drafted == self.NEWEST | {f"soccer-{day}" for day in range(1, 30)}
        assert run.entries_created == 34

    async def test_an_event_an_owners_rule_also_matches_uses_no_spot(self, db_session, scanning):
        await _name_rule(db_session, scanning)
        await _add_rule(db_session, scanning, name_condition("soccer"))
        await self._scan(
            db_session,
            scanning,
            [_google(1, title="Emma soccer"), *(_google(day) for day in range(2, 20))],
        )
        assert await self._drafted(db_session, scanning) == {f"day-{day}" for day in range(1, 7)}

    async def test_a_scanned_diary_still_drafts_its_events(self, db_session, scanning):
        await _name_rule(db_session, scanning, **SCANNED)
        run, queue = await self._scan(db_session, scanning, [_google(2), _google(1)])
        assert queue.stored_ids == ["day-1", "day-2"]
        assert run.entries_created == 2
        assert await self._drafted(db_session, scanning) == {"day-1", "day-2"}

    async def test_a_diary_without_a_name_rule_still_stores_its_events(self, db_session, scanning):
        _, queue = await self._scan(db_session, scanning, [_google(2), _google(1)])
        assert queue.stored_ids == ["day-1", "day-2"]

    async def test_a_per_series_rule_still_dates_its_entry_from_the_oldest_event(
        self, db_session, scanning
    ):
        await _name_rule(db_session, scanning)
        rule = await _add_rule(db_session, scanning, name_condition("soccer"))
        rule.options = {**OPTIONS, "recurring": "per_series"}
        await db_session.commit()
        await self._scan(
            db_session,
            scanning,
            [_google(day, title="soccer", recurringEventId="weekly") for day in (10, 60, 20)],
        )
        dates = await db_session.execute(
            select(Entry.entry_date).where(Entry.diary_id == scanning.id)
        )
        assert list(dates.scalars()) == [(_ago(60) - timedelta(hours=1)).date()]

    async def test_a_rules_error_is_recorded_and_the_next_scan_chooses(self, db_session, scanning):
        rule = await _name_rule(db_session, scanning)
        with patch("app.workers.name_picks.pick_past_matches", side_effect=RuntimeError("x")):
            run, _ = await self._scan(
                db_session, scanning, [_google(day) for day in range(1, 9)]
            )
        assert [e["source"] for e in run.errors] == ["rules"]
        assert (await _rule(db_session, rule)).past_until is None
        await self._scan(db_session, scanning, [])
        assert await self._drafted(db_session, scanning) == self.NEWEST


class TestNewName:
    """The look-back when the diary's name is added or changed."""

    @pytest.fixture
    async def emma(self, db_session, diary) -> AutoCreationRule:
        diary.subject_name, diary.subject_relation = "Emma", "child"
        diary.name_rule_made_at = datetime.now(tz=UTC)
        await db_session.commit()
        return await _name_rule(db_session, diary, **SCANNED)

    async def _rename(self, db, diary, name) -> bool:
        await db.refresh(diary)
        diary.subject_name = name
        changed = await sync_name_rule(db, diary)
        await db.commit()
        return changed

    async def _task(self, diary) -> set[uuid.UUID]:
        return (await tasks.look_back_for_new_name(diary.id)).failed

    async def test_a_changed_name_gives_the_newest_five_for_it(self, db_session, diary, emma):
        mine = await _matches(db_session, diary, range(1, 4), checked=None)
        events = await _matches(db_session, diary, range(1, 30), title="Zoë swims")
        await tasks.evaluate_due_events(diary.id)
        assert await self._rename(db_session, diary, "Zoë")
        await self._task(diary)
        assert await _drafted_days(db_session, events) == [1, 2, 3, 4, 5]
        assert await _drafted_days(db_session, mine) == [1, 2, 3]

    async def test_each_new_name_gets_its_own_five(self, db_session, diary, emma):
        await self._rename(db_session, diary, "Zoë")
        zoe = await _matches(db_session, diary, range(1, 9), title="Zoë swims")
        await self._task(diary)
        await self._rename(db_session, diary, "Mia")
        mia = await _matches(db_session, diary, range(1, 9), title="Mia swims")
        await self._task(diary)
        assert await _drafted_days(db_session, zoe) == [1, 2, 3, 4, 5]
        assert await _drafted_days(db_session, mia) == [1, 2, 3, 4, 5]

    @pytest.mark.parametrize(("tier", "made"), [("free", 3), ("plus", 5)])
    async def test_new_capitals_are_not_a_new_name(self, db_session, diary, emma, tier, made):
        (await db_session.get(User, diary.owner_user_id)).subscription_tier = tier
        await self._rename(db_session, diary, "zoë")
        events = await _matches(db_session, diary, range(1, 20), title="Zoë swims")
        await self._task(diary)
        for name in ("Zoë", "ZOË", "Zoë"):
            assert not await self._rename(db_session, diary, name)
            await self._task(diary)
            await _choose(diary)
        assert await _drafted_days(db_session, events) == list(range(1, made + 1))
        assert (await _rule(db_session, emma)).condition == name_condition("Zoë")

    @pytest.mark.parametrize(("tier", "made"), [("free", 3), ("plus", 5)])
    async def test_going_back_to_a_name_adds_none(self, db_session, diary, emma, tier, made):
        (await db_session.get(User, diary.owner_user_id)).subscription_tier = tier
        await self._rename(db_session, diary, "Zoë")
        events = await _matches(db_session, diary, range(1, 20), title="Zoë swims")
        await self._task(diary)
        entry = await db_session.get(Entry, (await _stored(db_session, events[2])).entry_id)
        entry.deleted_at = datetime.now(tz=UTC)  # in the trash it still counts
        await db_session.commit()
        for name in ("Zoe", "Zoë"):
            assert await self._rename(db_session, diary, name)
            await self._task(diary)
            await _choose(diary)
        late = await _matches(db_session, diary, (0.5,), title="Zoë swims")  # no spot is free
        await _choose(diary)
        assert await _drafted_days(db_session, events | late) == list(range(1, made + 1))

    async def test_going_back_drafts_the_newer_events_the_typo_missed(
        self, db_session, diary, emma
    ):
        await self._rename(db_session, diary, "Zoë")
        events = await _matches(db_session, diary, range(5, 15), title="Zoë swims")
        await self._task(diary)
        await self._rename(db_session, diary, "Zoe")
        missed = await _matches(db_session, diary, (1, 2), title="Zoë swims")
        await self._task(diary)
        await _choose(diary)
        await self._rename(db_session, diary, "Zoë")
        await self._task(diary)
        assert await _drafted_days(db_session, missed) == [1, 2]
        assert await _drafted_days(db_session, events) == [5, 6, 7, 8, 9]

    async def test_a_retry_adds_none(self, db_session, diary, emma):
        await self._rename(db_session, diary, "Zoë")
        events = await _matches(db_session, diary, range(1, 12), title="Zoë swims")
        await self._task(diary)
        await self._task(diary)
        assert await _drafted_days(db_session, events) == [1, 2, 3, 4, 5]

    async def test_a_failed_event_is_made_by_the_retry(self, db_session, diary, emma):
        await self._rename(db_session, diary, "Zoë")
        events = await _matches(db_session, diary, range(1, 12), title="Zoë swims")
        with _failing(events[1]):
            assert await self._task(diary) == {events[1].id}
        assert await self._task(diary) == set()
        assert await _drafted_days(db_session, events) == [1, 2, 3, 4, 5]

    async def test_a_name_saved_before_the_first_scan_chooses_nothing(self, db_session, diary):
        rule = await _name_rule(db_session, diary)
        await self._task(diary)
        assert (await _rule(db_session, rule)).past_until is None

    async def test_a_name_with_no_match_waits_for_the_next_scan(self, db_session, diary, emma):
        await self._rename(db_session, diary, "Zoë")
        await self._task(diary)
        assert (await _rule(db_session, emma)).past_until is None
        await _choose(diary)  # the next scan
        assert (await _rule(db_session, emma)).past_until is not None

    async def test_a_name_saved_while_a_scan_runs_waits(self, db_session, diary, emma):
        await self._rename(db_session, diary, "Zoë")
        events = await _matches(db_session, diary, range(1, 9), title="Zoë swims")
        redis = get_redis()
        await redis.set(f"scan_lock:{diary.id}", "1")
        try:
            with pytest.raises(tasks.ScanRunning):
                await self._task(diary)
        finally:
            await redis.delete(f"scan_lock:{diary.id}")
        assert (await _rule(db_session, emma)).past_until is None
        await self._task(diary)
        assert await _drafted_days(db_session, events) == [1, 2, 3, 4, 5]

    async def test_a_new_word_on_a_rule_that_is_off_keeps_its_choice(self, db_session, diary, emma):
        emma.enabled = False
        await db_session.commit()
        assert not await self._rename(db_session, diary, "Zoë")
        stored = await _rule(db_session, emma)
        assert stored.condition == name_condition("Zoë")
        assert (stored.past_until, stored.past_picks) == tuple(SCANNED.values())

    @pytest.mark.parametrize("name", ["Emma", "Emma Rose", None, "J"])
    async def test_no_new_word_keeps_its_choice(self, db_session, diary, emma, name):
        assert not await self._rename(db_session, diary, name)
        stored = await _rule(db_session, emma)
        assert (stored.past_until, stored.past_picks) == tuple(SCANNED.values())


async def test_the_picker_can_list_a_busy_month(client, db_session):
    auth = await register(client, f"cap-{uuid.uuid4().hex[:8]}@example.com")
    r = await client.post("/v1/diaries", json={"name": "D", "timezone": "UTC"}, headers=auth)
    diary_id = uuid.UUID(r.json()["id"])
    db_session.add_all(
        Event(
            diary_id=diary_id,
            source="google_calendar",
            external_id=str(n),
            occurred_at=_ago(1 + n / 10),
            ends_at=_ago(1 + n / 10),
            payload={"summary": "Standup"},
        )
        for n in range(250)
    )
    await db_session.commit()
    url = f"/v1/diaries/{diary_id}/calendar-events"
    r = await client.get(url, params={"limit": 1000}, headers=auth)
    assert r.status_code == 200, r.text
    assert len(r.json()) == 250
    r = await client.get(url, params={"limit": 1001}, headers=auth)
    assert r.status_code == 422
