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
from app.models import AutoCreationRule, Diary, Event
from tests.fixtures.factories import make_diary, make_user
from tests.integration.test_name_rule import name_condition
from tests.integration.test_name_rule_limit import (
    ANYTHING,
    _add_event,
    _add_rule,
    _ago,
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
