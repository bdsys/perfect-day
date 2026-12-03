"""The name rule makes at most 5 drafts from past events (row 79)."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import app.workers.tasks as tasks
from app.models import AutoCreationRule, Diary, Entry, Event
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
    assert {e["id"] for e in r.json()} == {str(events[day].id) for day in range(6, 30)}
    r = await client.post(
        f"/v1/diaries/{diary.id}/entries/from-event",
        json={"event_id": str(events[6].id)},
        headers=auth,
    )
    assert r.status_code == 201, r.text
    assert await _drafted_days(db_session, events) == [1, 2, 3, 4, 5, 6]
