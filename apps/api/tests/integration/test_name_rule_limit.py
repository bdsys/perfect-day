"""The name rule's 30-day limit, what lifts it, and the look-back."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import select, text

import app.workers.tasks as tasks
from app.models import AutoCreationRule, Diary, Entry, EntryRuleMatch, Event, OAuthToken
from tests.fixtures.factories import make_diary, make_entry, make_event, make_user
from tests.integration.sharing_helpers import register
from tests.integration.test_name_rule import MINE, OPTIONS, name_condition

ANYTHING = {"op": "AND", "children": [{"field": "title", "op": "contains", "value": "a"}]}
QUEUE = "app.workers.tasks.run_name_rule_task.delay"
# A name rule whose diary was scanned long ago: no event here is past (test_name_rule_cap.py).
SCANNED = {"past_until": datetime(1970, 1, 1, tzinfo=UTC), "past_picks": []}


def _ago(days: float) -> datetime:
    return datetime.now(tz=UTC) - timedelta(days=days)


async def _add_rule(db, diary, condition, source="user", **extra) -> AutoCreationRule:
    rule = AutoCreationRule(
        diary_id=diary.id, name="R", condition=condition, options=OPTIONS, source=source, **extra
    )
    db.add(rule)
    await db.commit()
    return rule


async def _add_event(db, diary, ended_days_ago: float, *, title="Emma swims", **extra) -> Event:
    """An hour-long event that ended this many days ago (a negative number: not yet)."""
    ends_at = _ago(ended_days_ago)
    start = ends_at - timedelta(hours=1)
    values = {
        "payload": {"summary": title, "start": {"dateTime": start.isoformat()}, "end": {}},
        "occurred_at": start,
        "ends_at": ends_at,
        **extra,
    }
    return await make_event(db, diary_id=diary.id, **values)


async def _stored(db, event) -> Event:
    return (
        await db.execute(
            select(Event).where(Event.id == event.id).execution_options(populate_existing=True)
        )
    ).scalar_one()


async def _has_entry(db, event) -> bool:
    return (await _stored(db, event)).entry_id is not None


async def _matched_rules(db, event) -> set[uuid.UUID]:
    entry_id = (await _stored(db, event)).entry_id
    rows = await db.execute(
        select(EntryRuleMatch.rule_id).where(EntryRuleMatch.entry_id == entry_id)
    )
    return set(rows.scalars())


async def _entry_count(db, diary) -> int:
    return len((await db.execute(select(Entry.id).where(Entry.diary_id == diary.id))).all())


async def _look_back(diary, days=30) -> set[uuid.UUID]:
    run = await tasks.run_name_rule(diary.id, _ago(days), datetime.now(tz=UTC))
    assert run.failed == set()
    return run.entry_ids


async def _days_in_draft_order(db, events, drafts) -> list[int]:
    days = {str((await _stored(db, e)).entry_id): day for day, e in events.items()}
    return [days[call.args[0]] for call in drafts.delay.call_args_list]


def _failing(event):
    """The rules can't be run on this one event."""
    from app.workers.rules import evaluate_event_against_rules as real

    async def evaluate(event_id, *args, **kwargs):
        if event_id == str(event.id):
            raise RuntimeError("Emma swims")
        await real(event_id, *args, **kwargs)

    return patch("app.workers.rules.evaluate_event_against_rules", evaluate)


@pytest.fixture(autouse=True)
def drafts(client):
    """Drafts are recorded, not queued."""
    with patch("app.workers.tasks.generate_entry_draft") as task:
        yield task


@pytest.fixture
async def diary(db_session) -> Diary:
    owner = await make_user(db_session, subscription_tier="plus")
    return await make_diary(db_session, owner=owner, timezone="UTC")


@pytest.fixture
async def name_rule(db_session, diary) -> AutoCreationRule:
    return await _add_rule(
        db_session, diary, name_condition("Emma"), source="auto_name", **SCANNED
    )


class TestLimit:
    async def test_an_event_that_ended_29_days_ago_matches(self, db_session, diary, name_rule):
        event = await _add_event(db_session, diary, 29)
        assert await tasks.evaluate_due_events(diary.id) == {
            (await _stored(db_session, event)).entry_id
        }
        assert await _matched_rules(db_session, event) == {name_rule.id}

    async def test_an_event_that_ended_31_days_ago_does_not(self, db_session, diary, name_rule):
        event = await _add_event(db_session, diary, 31)
        assert await tasks.evaluate_due_events(diary.id) == set()
        stored = await _stored(db_session, event)
        assert stored.entry_id is None
        assert stored.rules_evaluated_at is not None

    async def test_the_end_counts_not_the_start(self, db_session, diary, name_rule):
        event = await _add_event(db_session, diary, 29, occurred_at=_ago(31))
        await tasks.evaluate_due_events(diary.id)
        assert await _has_entry(db_session, event)

    async def test_without_an_end_the_start_counts(self, db_session, diary, name_rule):
        old = await _add_event(db_session, diary, 31, ends_at=None)
        recent = await _add_event(db_session, diary, 29, ends_at=None)
        await tasks.evaluate_due_events(diary.id)
        assert not await _has_entry(db_session, old)
        assert (await _stored(db_session, old)).rules_evaluated_at is not None
        assert await _has_entry(db_session, recent)

    async def test_without_any_time_there_is_no_limit(self, db_session, diary, name_rule):
        event = await _add_event(db_session, diary, 31, ends_at=None)
        event.occurred_at = None
        await db_session.commit()
        await tasks.evaluate_due_events(diary.id)
        assert await _has_entry(db_session, event)

    def test_exactly_30_days_still_matches(self):
        from app.workers.rules import _past_name_limit

        now = datetime(2026, 12, 2, tzinfo=UTC)
        edge = now - timedelta(days=30)
        just_over = edge - timedelta(microseconds=1)
        assert not _past_name_limit(SimpleNamespace(ends_at=edge, occurred_at=None), now)
        assert not _past_name_limit(SimpleNamespace(ends_at=None, occurred_at=edge), now)
        assert _past_name_limit(SimpleNamespace(ends_at=just_over, occurred_at=None), now)
        assert _past_name_limit(SimpleNamespace(ends_at=None, occurred_at=just_over), now)

    async def test_a_hand_written_rule_has_no_limit(self, db_session, diary, name_rule):
        mine = await _add_rule(db_session, diary, ANYTHING)
        event = await _add_event(db_session, diary, 31)
        await tasks.evaluate_due_events(diary.id)
        assert await _matched_rules(db_session, event) == {mine.id}

    async def test_an_edited_name_rule_keeps_the_limit(self, db_session, diary):
        await _add_rule(
            db_session,
            diary,
            ANYTHING,
            source="auto_name",
            conditions_edited_at=_ago(1),
            **SCANNED,
        )
        old = await _add_event(db_session, diary, 31)
        recent = await _add_event(db_session, diary, 29)
        await tasks.evaluate_due_events(diary.id)
        assert not await _has_entry(db_session, old)
        assert await _has_entry(db_session, recent)


class TestApply:
    async def test_applying_the_name_rule_lifts_the_limit(self, db_session, diary, name_rule):
        event = await _add_event(db_session, diary, 31, rules_evaluated_at=_ago(1))
        await tasks._apply_rule_backfill(str(name_rule.id), 90)
        assert await _matched_rules(db_session, event) == {name_rule.id}

    async def test_applying_another_rule_does_not(self, db_session, diary, name_rule):
        mine = await _add_rule(db_session, diary, MINE)
        event = await _add_event(db_session, diary, 31, rules_evaluated_at=_ago(1))
        await tasks._apply_rule_backfill(str(mine.id), 90)
        assert not await _has_entry(db_session, event)


async def test_a_scan_with_past_days_does_not_lift_the_limit(db_session, diary, name_rule):
    db_session.add(
        OAuthToken(
            user_id=diary.owner_user_id,
            provider="google",
            access_token_ciphertext=b"not-a-real-ciphertext",
            scopes_granted=["calendar.readonly"],
        )
    )
    waiting = await _add_event(db_session, diary, 31)
    fetched = {
        "id": "fetched",
        "summary": "Emma swims",
        "start": {"dateTime": _ago(31).isoformat()},
        "end": {"dateTime": _ago(31).isoformat()},
    }
    with (
        patch("app.workers.token_refresh.ensure_fresh_access_token", AsyncMock(return_value="t")),
        patch("app.workers.calendar_sync._fetch_events", AsyncMock(return_value=([fetched], None))),
        patch("app.workers.tasks.ingest_calendar_event.delay") as ingest,
        patch("app.workers.tasks.evaluate_rules_for_event.delay") as evaluate,
    ):
        # The scan stores what it read and checks it in its own sweep (row 31).
        await tasks._scan_diary(str(diary.id), past_days=90)
    ingest.assert_not_called()
    evaluate.assert_not_called()

    assert (await _stored(db_session, waiting)).rules_evaluated_at is not None
    checked = await db_session.execute(
        select(Event.rules_evaluated_at).where(
            Event.diary_id == diary.id, Event.external_id == "fetched"
        )
    )
    assert checked.scalar_one() is not None
    assert await _entry_count(db_session, diary) == 0


class TestLookBack:
    async def test_makes_entries_for_events_already_checked(self, db_session, diary, name_rule):
        # A rule added after the scan: the look-back runs the name rule alone.
        await _add_rule(db_session, diary, ANYTHING)
        match = await _add_event(db_session, diary, 5, rules_evaluated_at=_ago(1))
        other = await _add_event(
            db_session, diary, 5, title="Dentist at ten", rules_evaluated_at=_ago(1)
        )
        made = await _look_back(diary)
        assert made == {(await _stored(db_session, match)).entry_id}
        assert await _matched_rules(db_session, match) == {name_rule.id}
        assert not await _has_entry(db_session, other)

    async def test_twice_makes_nothing_new(self, db_session, diary, name_rule):
        await _add_event(db_session, diary, 5, rules_evaluated_at=_ago(1))
        assert len(await _look_back(diary)) == 1
        assert await _look_back(diary) == set()
        assert await _entry_count(db_session, diary) == 1

    async def test_skips_events_outside_the_dates(self, db_session, diary, name_rule):
        event = await _add_event(db_session, diary, 31, rules_evaluated_at=_ago(1))
        assert await _look_back(diary) == set()
        assert not await _has_entry(db_session, event)

    async def test_a_long_event_counts_by_its_end(self, db_session, diary, name_rule):
        inside = await _add_event(
            db_session, diary, 29, occurred_at=_ago(31), rules_evaluated_at=_ago(1)
        )
        outside = await _add_event(
            db_session, diary, 31, occurred_at=_ago(33), rules_evaluated_at=_ago(1)
        )
        assert await _look_back(diary) == {(await _stored(db_session, inside)).entry_id}
        assert not await _has_entry(db_session, outside)

    async def test_without_an_end_the_start_decides(self, db_session, diary, name_rule):
        events = {
            day: await _add_event(db_session, diary, day, ends_at=None, rules_evaluated_at=_ago(1))
            for day in (29, 31)
        }
        await _look_back(diary)
        assert await _has_entry(db_session, events[29])
        assert not await _has_entry(db_session, events[31])

    async def test_without_a_start_the_end_decides(self, db_session, diary, name_rule):
        events = {
            day: await _add_event(db_session, diary, day, rules_evaluated_at=_ago(1))
            for day in (29, 31, 5)
        }
        for event in events.values():
            event.occurred_at = None
        events[5].ends_at = None  # no time at all: not in any dates
        await db_session.commit()
        await _look_back(diary)
        assert await _has_entry(db_session, events[29])
        assert not await _has_entry(db_session, events[31])
        assert not await _has_entry(db_session, events[5])

    async def test_without_a_start_an_end_on_the_edge(self, db_session, diary, name_rule):
        start, end = _ago(20), _ago(10)
        at_start, at_end = [
            await _add_event(db_session, diary, 15, ends_at=edge, rules_evaluated_at=_ago(1))
            for edge in (start, end)
        ]
        at_start.occurred_at = at_end.occurred_at = None
        await db_session.commit()
        await tasks.run_name_rule(diary.id, start, end)
        assert not await _has_entry(db_session, at_start)
        assert await _has_entry(db_session, at_end)

    async def test_skips_events_that_have_not_ended(self, db_session, diary, name_rule):
        await _add_event(db_session, diary, -2, rules_evaluated_at=_ago(1))
        await _add_event(
            db_session, diary, -1, occurred_at=_ago(1), rules_evaluated_at=_ago(1)
        )  # going on now
        assert await _look_back(diary) == set()
        assert await _entry_count(db_session, diary) == 0

    async def test_skips_events_not_yet_checked(self, db_session, diary, name_rule):
        mine = await _add_rule(db_session, diary, ANYTHING)
        event = await _add_event(db_session, diary, 5)
        assert await _look_back(diary) == set()
        stored = await _stored(db_session, event)
        assert (stored.entry_id, stored.rules_evaluated_at) == (None, None)
        # The next scan gives every rule its turn.
        await tasks.evaluate_due_events(diary.id)
        assert await _matched_rules(db_session, event) == {name_rule.id, mine.id}

    @pytest.mark.parametrize("trashed", [False, True])
    async def test_skips_events_with_an_entry(self, db_session, diary, name_rule, trashed):
        entry = await make_entry(db_session, diary)
        if trashed:
            entry.deleted_at = _ago(0)
        event = await _add_event(db_session, diary, 5, rules_evaluated_at=_ago(1))
        event.entry_id = entry.id
        await db_session.commit()
        assert await _look_back(diary) == set()
        assert (await _stored(db_session, event)).entry_id == entry.id
        assert await _entry_count(db_session, diary) == 1

    async def test_skips_a_read_only_diary(self, db_session):
        owner = await make_user(db_session)  # Free: one diary
        await make_diary(db_session, owner=owner, name="First")
        second = await make_diary(db_session, owner=owner, name="Second")
        await _add_rule(db_session, second, name_condition("Emma"), source="auto_name")
        event = await _add_event(db_session, second, 5, rules_evaluated_at=_ago(1))
        assert await _look_back(second) == set()
        assert not await _has_entry(db_session, event)

    async def test_skips_a_deleted_diary(self, db_session, diary, name_rule):
        event = await _add_event(db_session, diary, 5, rules_evaluated_at=_ago(1))
        diary.deleted_at = _ago(0)
        await db_session.commit()
        assert await _look_back(diary) == set()
        assert not await _has_entry(db_session, event)

    async def test_skips_other_diaries(self, db_session, diary, name_rule):
        other = await make_diary(db_session, owner=await make_user(db_session), name="Other")
        event = await _add_event(db_session, other, 5, rules_evaluated_at=_ago(1))
        assert await _look_back(diary) == set()
        assert not await _has_entry(db_session, event)

    async def test_a_rule_turned_off_does_nothing(self, db_session, diary, name_rule):
        name_rule.enabled = False
        await db_session.commit()
        event = await _add_event(db_session, diary, 5, rules_evaluated_at=_ago(1))
        assert await _look_back(diary) == set()
        assert not await _has_entry(db_session, event)

    async def test_without_a_name_rule_does_nothing(self, db_session, diary):
        await _add_rule(db_session, diary, ANYTHING)
        event = await _add_event(db_session, diary, 5, rules_evaluated_at=_ago(1))
        assert await _look_back(diary) == set()
        assert not await _has_entry(db_session, event)

    async def test_a_failing_event_is_made_on_the_next_run(self, db_session, diary, name_rule):
        bad = await _add_event(db_session, diary, 4, rules_evaluated_at=_ago(1))
        good = await _add_event(db_session, diary, 5, rules_evaluated_at=_ago(1))
        start, end = _ago(30), datetime.now(tz=UTC)
        with _failing(bad), patch("app.workers.tasks.log") as log:
            first = await tasks.run_name_rule(diary.id, start, end)
        assert first == ({(await _stored(db_session, good)).entry_id}, {bad.id})
        log.warning.assert_called_once_with(
            "name_rule_event_failed", event_id=str(bad.id), error_class="RuntimeError"
        )
        assert "Emma" not in repr(log.mock_calls)

        second = await tasks.run_name_rule(diary.id, start, end)
        assert second == ({(await _stored(db_session, bad)).entry_id}, set())
        assert await _entry_count(db_session, diary) == 2

    async def test_every_event_failing_is_reported(self, db_session, diary, name_rule):
        event = await _add_event(db_session, diary, 4, rules_evaluated_at=_ago(1))
        with _failing(event):
            assert await tasks.run_name_rule(diary.id, _ago(30), _ago(0)) == (set(), {event.id})

    async def test_the_sweep_logs_its_own_failures(self, db_session, diary, name_rule):
        event = await _add_event(db_session, diary, 4)
        with _failing(event), patch("app.workers.tasks.log") as log:
            assert await tasks.evaluate_due_events(diary.id) == set()
        log.warning.assert_called_once_with(
            "evaluate_due_event_failed", event_id=str(event.id), error_class="RuntimeError"
        )


class TestTask:
    """Celery runs the retries here itself, at once and in this process."""

    DIARY = str(uuid.uuid4())

    def _run(self, outcomes):
        run = AsyncMock(side_effect=outcomes)
        with patch("app.workers.tasks.look_back_for_new_name", run):
            result = tasks.run_name_rule_task.apply(args=(self.DIARY,), throw=False)
        return run, result

    def test_looks_back_once(self):
        run, result = self._run([tasks.NameRuleRun(set(), set())])
        assert result.successful()
        run.assert_awaited_once_with(uuid.UUID(self.DIARY))

    def test_a_job_the_release_before_queued_still_runs(self):
        run = AsyncMock(return_value=tasks.NameRuleRun(set(), set()))
        with patch("app.workers.tasks.look_back_for_new_name", run):
            result = tasks.run_name_rule_task.apply(
                args=(self.DIARY, 30), kwargs={"until": "2026-12-03T00:00:00+00:00"}, throw=False
            )
        assert result.successful()
        run.assert_awaited_once_with(uuid.UUID(self.DIARY))

    @pytest.mark.parametrize("made", [set(), {uuid.uuid4()}])  # every event failed, or some
    def test_a_failed_event_is_tried_again(self, made):
        failed = tasks.NameRuleRun(made, {uuid.uuid4()})
        run, result = self._run([failed, tasks.NameRuleRun(set(), set())])
        assert result.successful()
        assert run.await_count == 2

    @pytest.mark.parametrize("error", [ConnectionError("db"), "scan"])
    def test_an_error_or_a_running_scan_is_tried_again(self, error):
        error = tasks.ScanRunning("d") if error == "scan" else error
        run, result = self._run([error, tasks.NameRuleRun(set(), set())])
        assert result.successful()
        assert run.await_count == 2

    def test_gives_up_after_three_retries(self):
        run, result = self._run([tasks.NameRuleRun(set(), {uuid.uuid4()})] * 9)
        assert result.failed()
        assert run.await_count == 4


class TestNewestFirst:
    async def test_the_sweep(self, db_session, diary, name_rule, drafts):
        events = {day: await _add_event(db_session, diary, day) for day in (9, 2, 20, 5)}
        await tasks.evaluate_due_events(diary.id)
        assert await _days_in_draft_order(db_session, events, drafts) == [2, 5, 9, 20]

    async def test_the_sweep_leaves_events_without_a_time_to_the_end(
        self, db_session, diary, name_rule, drafts
    ):
        events = {day: await _add_event(db_session, diary, day) for day in (9, 99, 2)}
        events[99].occurred_at = events[99].ends_at = None
        await db_session.commit()
        await tasks.evaluate_due_events(diary.id)
        assert await _days_in_draft_order(db_session, events, drafts) == [2, 9, 99]

    async def test_the_look_back(self, db_session, diary, name_rule, drafts):
        events = {
            day: await _add_event(db_session, diary, day, rules_evaluated_at=_ago(1))
            for day in (9, 2, 20, 5)
        }
        await _look_back(diary)
        assert await _days_in_draft_order(db_session, events, drafts) == [2, 5, 9, 20]


class TestSeriesOldestFirst:
    """One entry per series takes its date from the first event handled."""

    PER_SERIES = {**OPTIONS, "recurring": "per_series"}

    async def _series(self, db_session, diary, **extra) -> dict[int, Event]:
        events = {}
        for day in (9, 2, 20, 5):
            event = await _add_event(db_session, diary, day, **extra)
            event.payload = {**event.payload, "recurringEventId": "weekly"}
            events[day] = event
        await db_session.commit()
        return events

    async def _entry_dates(self, db_session, diary) -> list:
        rows = await db_session.execute(select(Entry.entry_date).where(Entry.diary_id == diary.id))
        return list(rows.scalars())

    async def test_the_sweep(self, db_session, diary):
        rule = await _add_rule(db_session, diary, ANYTHING)
        rule.options = self.PER_SERIES
        events = await self._series(db_session, diary)
        await tasks.evaluate_due_events(diary.id)
        assert await self._entry_dates(db_session, diary) == [events[20].occurred_at.date()]

    async def test_the_look_back(self, db_session, diary, name_rule):
        name_rule.options = self.PER_SERIES
        events = await self._series(db_session, diary, rules_evaluated_at=_ago(1))
        await _look_back(diary)
        assert await self._entry_dates(db_session, diary) == [events[20].occurred_at.date()]

    async def test_any_rule_per_series_sets_the_order_for_the_diary(
        self, db_session, diary, name_rule, drafts
    ):
        (await _add_rule(db_session, diary, MINE)).options = self.PER_SERIES
        await db_session.commit()
        for checked in (None, _ago(1)):
            drafts.delay.reset_mock()
            events = {
                day: await _add_event(db_session, diary, day, rules_evaluated_at=checked)
                for day in (9, 2, 20)
            }
            await tasks.evaluate_due_events(diary.id)
            await _look_back(diary)
            assert await _days_in_draft_order(db_session, events, drafts) == [20, 9, 2]

    async def test_a_rule_turned_off_or_in_another_diary_changes_nothing(
        self, db_session, diary, name_rule, drafts
    ):
        other = await make_diary(db_session, owner=await make_user(db_session), name="Other")
        off = await _add_rule(db_session, diary, MINE, enabled=False)
        elsewhere = await _add_rule(db_session, other, MINE)
        off.options = elsewhere.options = self.PER_SERIES
        await db_session.commit()
        events = {day: await _add_event(db_session, diary, day) for day in (9, 2, 20)}
        await tasks.evaluate_due_events(diary.id)
        assert await _days_in_draft_order(db_session, events, drafts) == [2, 9, 20]


class TestSavingSettings:
    @pytest.fixture
    async def auth(self, client):
        return await register(client, f"look-back-{uuid.uuid4().hex[:8]}@example.com")

    async def _create(self, client, auth, name=None) -> dict:
        r = await client.post(
            "/v1/diaries",
            json={
                "name": "D",
                "timezone": "UTC",
                "subject_name": name,
                "subject_relation": "child",
            },
            headers=auth,
        )
        assert r.status_code == 201, r.text
        return r.json()

    async def _save(self, client, auth, diary, **changes) -> dict:
        r = await client.patch(f"/v1/diaries/{diary['id']}", json=changes, headers=auth)
        assert r.status_code == 200, r.text
        return r.json()

    async def test_creating_a_diary_queues_none(self, client, auth):
        with patch(QUEUE) as queue:
            await self._create(client, auth, "Emma")
        queue.assert_not_called()

    async def test_adding_a_name_queues_one(self, client, auth):
        diary = await self._create(client, auth)
        with patch(QUEUE) as queue:
            await self._save(client, auth, diary, subject_name="Emma")
        queue.assert_called_once_with(diary["id"])

    async def test_changing_the_name_queues_one(self, client, auth):
        diary = await self._create(client, auth, "Emma")
        with patch(QUEUE) as queue:
            await self._save(client, auth, diary, subject_name="Zoë")
        queue.assert_called_once_with(diary["id"])

    async def test_the_change_is_saved_before_it_is_queued(self, client, auth, sync_engine):
        diary = await self._create(client, auth, "Emma")
        seen = []

        def queued(diary_id):
            with sync_engine.connect() as conn:
                seen.append(
                    conn.execute(
                        text("SELECT condition FROM auto_creation_rules WHERE diary_id = :d"),
                        {"d": diary_id},
                    ).scalar_one()
                )

        with patch(QUEUE, side_effect=queued):
            await self._save(client, auth, diary, subject_name="Zoë")
        assert seen == [name_condition("Zoë")]

    @pytest.mark.parametrize(
        "changes",
        [
            {"tone_hint": "plain", "subject_name": "Emma Rose", "subject_relation": "child"},
            {"subject_name": "Emma Kate"},  # the same first word
            {"subject_name": None},
            {"subject_name": "J"},
        ],
    )
    async def test_no_new_word_queues_none(self, client, auth, changes):
        diary = await self._create(client, auth, "Emma Rose")
        with patch(QUEUE) as queue:
            await self._save(client, auth, diary, **changes)
        queue.assert_not_called()

    @pytest.mark.parametrize("change", [{"enabled": False}, {"condition": MINE}])
    async def test_a_rule_turned_off_or_edited_queues_none(self, client, auth, change):
        diary = await self._create(client, auth, "Emma")
        rules = (await client.get(f"/v1/diaries/{diary['id']}/rules", headers=auth)).json()
        r = await client.patch(f"/v1/rules/{rules[0]['id']}", json=change, headers=auth)
        assert r.status_code == 200, r.text
        with patch(QUEUE) as queue:
            await self._save(client, auth, diary, subject_name="Zoë")
        queue.assert_not_called()

    async def test_a_new_home_place_queues_none(self, client, auth):
        diary = await self._create(client, auth, "Emma")
        with (
            patch(QUEUE) as queue,
            patch("app.workers.tasks.refresh_diary_locations.delay") as home,
        ):
            await self._save(client, auth, diary, lat=47.98, lon=-122.2, location_name="Everett")
        queue.assert_not_called()
        home.assert_called_once_with(diary["id"])

    async def test_a_name_and_a_home_place_together_queue_both(self, client, auth):
        diary = await self._create(client, auth, "Emma")
        with (
            patch(QUEUE) as queue,
            patch("app.workers.tasks.refresh_diary_locations.delay") as home,
        ):
            await self._save(client, auth, diary, subject_name="Zoë", lat=47.98, lon=-122.2)
        queue.assert_called_once_with(diary["id"])
        home.assert_called_once_with(diary["id"])

    async def test_a_queue_failure_does_not_fail_the_save(self, client, auth, caplog):
        diary = await self._create(client, auth)
        with patch(QUEUE, side_effect=ConnectionError("broker down")):
            saved = await self._save(client, auth, diary, subject_name="Emma")
        assert saved["subject_name"] == "Emma"
        rules = (await client.get(f"/v1/diaries/{diary['id']}/rules", headers=auth)).json()
        assert [rule["source"] for rule in rules] == ["auto_name"]
        assert "run_name_rule_queue_failed" in caplog.text
        assert "Emma" not in caplog.text
