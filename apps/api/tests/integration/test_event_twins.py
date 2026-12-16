"""Copies of one happening in the calendar make one entry, not one each (row 101)."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from httpx import AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

import app.workers.tasks as tasks
from app.core.database import get_session_factory
from app.models import (
    AutoCreationRule,
    Diary,
    Entry,
    EntryRuleMatch,
    Event,
    PhotoImport,
    RuleSeriesClaim,
    User,
)
from app.workers.event_changes import release_event_from_entry
from app.workers.name_picks import pick_past_matches, run_past_picks
from app.workers.twins import merge_twin_drafts
from tests.fixtures.factories import (
    make_diary,
    make_entry_photo,
    make_event,
    make_photo,
    make_user,
)
from tests.integration.test_name_rule import name_condition
from tests.integration.test_name_rule_limit import ANYTHING, _add_rule

START = (datetime.now(tz=UTC) - timedelta(days=2)).replace(minute=0, second=0, microsecond=0)


@pytest.fixture(autouse=True)
def drafts(client):
    """Drafts are recorded, not queued."""
    with patch("app.workers.tasks.generate_entry_draft") as task:
        yield task


@pytest.fixture
async def diary(db_session) -> Diary:
    owner = await make_user(db_session, subscription_tier="plus")
    return await make_diary(db_session, owner=owner, timezone="UTC")


async def _copy(
    db: AsyncSession,
    diary: Diary,
    title: str = "Swim class",
    *,
    start: datetime = START,
    hours: float = 1,
    entry: Entry | None = None,
    **payload,
) -> Event:
    """One copy of an event in the calendar, already over."""
    return await make_event(
        db,
        diary_id=diary.id,
        entry=entry,
        payload={
            "summary": title,
            "location": "",
            "description": "",
            "start": {"dateTime": start.isoformat()},
            "end": {"dateTime": (start + timedelta(hours=hours)).isoformat()},
            "status": "confirmed",
            "attendees": [],
            **payload,
        },
        occurred_at=start,
        ends_at=start + timedelta(hours=hours),
        rules_evaluated_at=datetime.now(tz=UTC) if entry is not None else None,
    )


async def _entry(
    db: AsyncSession,
    diary: Diary,
    *,
    body_source: str = "llm",
    status: str = "draft",
    creation_source: str = "rule",
    created_at: datetime | None = None,
) -> Entry:
    entry = Entry(
        diary_id=diary.id,
        entry_date=START.date(),
        title="Swim class",
        body_markdown="Swim class at four.",
        body_source=body_source,
        status=status,
        created_by="auto",
        creation_source=creation_source,
    )
    if created_at is not None:
        entry.created_at = created_at
    db.add(entry)
    await db.commit()
    return entry


async def _entry_of(db: AsyncSession, event: Event) -> uuid.UUID | None:
    return (
        await db.execute(
            select(Event.entry_id)
            .where(Event.id == event.id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()


async def _live_entries(db: AsyncSession, diary: Diary) -> list[uuid.UUID]:
    return list(
        (
            await db.execute(
                select(Entry.id).where(Entry.diary_id == diary.id, Entry.deleted_at.is_(None))
            )
        ).scalars()
    )


async def _deleted(db: AsyncSession, entry: Entry) -> bool:
    return (
        await db.execute(select(Entry.deleted_at).where(Entry.id == entry.id))
    ).scalar_one() is not None


class TestRules:
    async def test_two_copies_make_one_entry_and_one_draft(self, db_session, diary, drafts):
        await _add_rule(db_session, diary, ANYTHING)
        mine = await _copy(db_session, diary)
        dads = await _copy(db_session, diary, "swim  CLASS", hours=1.5)  # his end differs

        made = await tasks.evaluate_due_events(diary.id)

        assert len(made) == 1
        assert await _entry_of(db_session, mine) == await _entry_of(db_session, dads)
        assert drafts.delay.call_count == 1

    async def test_same_ical_uid_with_another_title(self, db_session, diary):
        await _add_rule(db_session, diary, ANYTHING)
        a = await _copy(db_session, diary, "Swim", iCalUID="abc@google.com")
        b = await _copy(db_session, diary, "Emma swim (Dad)", iCalUID="abc@google.com")
        await tasks.evaluate_due_events(diary.id)
        assert await _entry_of(db_session, a) == await _entry_of(db_session, b) is not None

    async def test_a_copy_checked_first_that_no_rule_took_goes_along(self, db_session, diary):
        await _add_rule(db_session, diary, ANYTHING)  # titles containing "a"
        plain = await _copy(db_session, diary, "Swim", iCalUID="uid-2")
        await tasks.evaluate_due_events(diary.id)  # matches nothing: stays out
        assert await _entry_of(db_session, plain) is None
        dads = await _copy(db_session, diary, "Emma swim (Dad)", iCalUID="uid-2")
        await tasks.evaluate_due_events(diary.id)
        assert await _entry_of(db_session, plain) == await _entry_of(db_session, dads) is not None

    async def test_another_event_at_the_same_time_still_gets_its_own(self, db_session, diary):
        await _add_rule(db_session, diary, ANYTHING)
        swim = await _copy(db_session, diary)
        piano = await _copy(db_session, diary, "Piano")
        await tasks.evaluate_due_events(diary.id)
        assert await _entry_of(db_session, swim) != await _entry_of(db_session, piano)
        assert len(await _live_entries(db_session, diary)) == 2

    async def test_a_late_copy_joins_a_published_entry_without_a_draft(
        self, db_session, diary, drafts
    ):
        await _add_rule(db_session, diary, ANYTHING)
        entry = await _entry(db_session, diary, status="published", body_source="user")
        await _copy(db_session, diary, entry=entry)
        late = await _copy(db_session, diary)

        await tasks.evaluate_due_events(diary.id)

        assert await _entry_of(db_session, late) == entry.id
        drafts.delay.assert_not_called()
        published = (
            await db_session.execute(
                select(Entry.status, Entry.body_markdown).where(Entry.id == entry.id)
            )
        ).one()
        assert tuple(published) == ("published", "Swim class at four.")

    async def test_a_copy_joins_even_when_no_rule_matches_it(self, db_session, diary):
        await _add_rule(db_session, diary, name_condition("Emma"))
        entry = await _entry(db_session, diary)
        await _copy(db_session, diary, "Emma swim", iCalUID="uid-1", entry=entry)
        copy = await _copy(db_session, diary, "Swim class", iCalUID="uid-1")
        await tasks.evaluate_due_events(diary.id)
        assert await _entry_of(db_session, copy) == entry.id

    async def test_a_copy_of_one_in_the_trash_makes_nothing(self, db_session, diary, drafts):
        await _add_rule(db_session, diary, ANYTHING)
        thrown_out = await _entry(db_session, diary)
        await _copy(db_session, diary, entry=thrown_out)
        thrown_out.deleted_at = datetime.now(tz=UTC)
        await db_session.commit()
        copy = await _copy(db_session, diary)

        await tasks.evaluate_due_events(diary.id)

        assert await _entry_of(db_session, copy) is None
        assert await _live_entries(db_session, diary) == []
        drafts.delay.assert_not_called()

    async def test_a_copy_that_is_still_going_on_is_left_alone(self, db_session, diary):
        await _add_rule(db_session, diary, ANYTHING)
        short = await _copy(db_session, diary, "Camp")
        week = await _copy(db_session, diary, "Camp", hours=24 * 5)  # ends in three days
        await tasks.evaluate_due_events(diary.id)
        assert await _entry_of(db_session, short) is not None
        assert await _entry_of(db_session, week) is None

    async def test_the_place_is_looked_up_again_when_a_copy_joins(self, db_session, diary):
        await _add_rule(db_session, diary, ANYTHING)
        entry = await _entry(db_session, diary)
        await _copy(db_session, diary, entry=entry)
        await _copy(db_session, diary, location="1 Pool St, Springfield")
        with patch("app.workers.tasks.queue_location_refresh") as refresh:
            await tasks.evaluate_due_events(diary.id)
        refresh.assert_called_once_with(entry.id)


class TestPicker:
    async def _owner(self, client: AsyncClient, email: str) -> tuple[dict, Diary]:
        r = await client.post(
            "/v1/auth/register",
            json={"ai_agreement": True, "email": email, "password": "Password1!"},
        )
        auth = {"Authorization": f"Bearer {r.json()['access_token']}"}
        diary = (
            await client.post("/v1/diaries", json={"name": "D", "timezone": "UTC"}, headers=auth)
        ).json()
        return auth, Diary(id=uuid.UUID(diary["id"]))

    async def test_lists_a_happening_once(self, client, db_session):
        auth, diary = await self._owner(client, "twins-list@example.com")
        await _copy(db_session, diary)
        await _copy(db_session, diary, "Swim Class")
        await _copy(db_session, diary, "Piano")

        r = await client.get(f"/v1/diaries/{diary.id}/calendar-events", headers=auth)

        assert sorted(e["summary"].casefold() for e in r.json()) == ["piano", "swim class"]

    async def test_hides_a_copy_of_one_already_in_the_diary(self, client, db_session):
        auth, diary = await self._owner(client, "twins-hide@example.com")
        entry = await _entry(db_session, diary)
        await _copy(db_session, diary, entry=entry)
        await _copy(db_session, diary)

        r = await client.get(f"/v1/diaries/{diary.id}/calendar-events", headers=auth)

        assert r.json() == []

    async def test_picking_one_takes_its_copies_along(self, client, db_session, drafts):
        auth, diary = await self._owner(client, "twins-pick@example.com")
        mine = await _copy(db_session, diary)
        dads = await _copy(db_session, diary)

        r = await client.post(
            f"/v1/diaries/{diary.id}/entries/from-event",
            json={"event_id": str(mine.id)},
            headers=auth,
        )

        assert r.status_code == 201
        assert await _entry_of(db_session, dads) == uuid.UUID(r.json()["id"])
        assert len(r.json()["events"]) == 1, "the entry shows the happening once"
        assert drafts.delay.call_count == 1

    async def test_picking_a_copy_of_one_in_the_diary_opens_that_entry(
        self, client, db_session, drafts
    ):
        auth, diary = await self._owner(client, "twins-pick-again@example.com")
        entry = await _entry(db_session, diary, body_source="user")
        await _copy(db_session, diary, entry=entry)
        copy = await _copy(db_session, diary)

        r = await client.post(
            f"/v1/diaries/{diary.id}/entries/from-event",
            json={"event_id": str(copy.id)},
            headers=auth,
        )

        assert r.status_code == 201
        assert r.json()["id"] == str(entry.id)
        assert await _entry_of(db_session, copy) == entry.id
        assert await _live_entries(db_session, diary) == [entry.id]
        drafts.delay.assert_not_called()

    async def test_picking_one_with_a_copy_still_asks_always_add(self, client, db_session):
        auth, diary = await self._owner(client, "twins-always@example.com")
        mine = await _copy(db_session, diary)
        await _copy(db_session, diary)
        r = await client.post(
            f"/v1/diaries/{diary.id}/entries/from-event",
            json={"event_id": str(mine.id)},
            headers=auth,
        )
        ask = await client.get(f"/v1/entries/{r.json()['id']}/always-rule", headers=auth)
        assert ask.json() == {"title": "Swim class"}


class TestNamePicks:
    async def _name_rule(self, db: AsyncSession) -> tuple[Diary, AutoCreationRule]:
        owner = await make_user(db)  # Free: 3 past events
        diary = await make_diary(db, owner=owner, timezone="UTC")
        return diary, await _add_rule(db, diary, name_condition("Emma"), source="auto_name")

    async def _run(self, diary: Diary) -> None:
        await pick_past_matches(diary.id, synced=True)
        await run_past_picks(diary.id)

    async def test_copies_leave_the_other_spots_free_for_later(self, db_session):
        diary, _ = await self._name_rule(db_session)
        for _ in range(3):
            await _copy(db_session, diary, "Emma swims")
        await db_session.commit()  # created_at is the transaction's start: end the open one
        await self._run(diary)
        later = [
            await _copy(db_session, diary, "Emma swims", start=START - timedelta(days=d))
            for d in (1, 2)
        ]
        await self._run(diary)
        assert all([await _entry_of(db_session, e) for e in later])

    async def test_a_copy_of_one_in_the_trash_takes_no_spot(self, db_session):
        diary, _ = await self._name_rule(db_session)
        thrown_out = await _entry(db_session, diary)
        await _copy(db_session, diary, "Emma swims", entry=thrown_out)
        thrown_out.deleted_at = datetime.now(tz=UTC)
        await db_session.commit()
        await _copy(db_session, diary, "Emma swims")
        others = [
            await _copy(db_session, diary, "Emma swims", start=START - timedelta(days=d))
            for d in (1, 2, 3)
        ]
        await self._run(diary)
        assert all([await _entry_of(db_session, e) for e in others])

    async def test_copies_on_two_drafts_it_made_take_one_spot(self, db_session):
        diary, rule = await self._name_rule(db_session)
        for _ in range(2):
            drafted = await _entry(db_session, diary, body_source="user")
            db_session.add(EntryRuleMatch(entry_id=drafted.id, rule_id=rule.id))
            await _copy(db_session, diary, "Emma swims", entry=drafted)
        others = [
            await _copy(db_session, diary, "Emma swims", start=START - timedelta(days=d))
            for d in (1, 2, 3)
        ]
        await self._run(diary)
        assert [await _entry_of(db_session, e) is not None for e in others] == [True, True, False]

    async def test_two_copies_take_one_spot(self, db_session):
        owner = await make_user(db_session)  # Free: 3 past events
        diary = await make_diary(db_session, owner=owner, timezone="UTC")
        await _add_rule(db_session, diary, name_condition("Emma"), source="auto_name")
        days = [START - timedelta(days=d) for d in range(4)]
        newest = [await _copy(db_session, diary, "Emma swims", start=days[0]) for _ in range(2)]
        others = [await _copy(db_session, diary, "Emma swims", start=d) for d in days[1:]]

        await pick_past_matches(diary.id, synced=True)
        await run_past_picks(diary.id)

        entries = {await _entry_of(db_session, e) for e in [*newest, *others]}
        assert len(await _live_entries(db_session, diary)) == 3
        assert await _entry_of(db_session, newest[0]) == await _entry_of(db_session, newest[1])
        assert await _entry_of(db_session, others[-1]) is None, "the 4th happening has no spot"
        assert None in entries

    async def test_a_happening_drafted_before_with_both_copies_counts_once(self, db_session):
        owner = await make_user(db_session)  # Free: 3 past events
        diary = await make_diary(db_session, owner=owner, timezone="UTC")
        rule = await _add_rule(db_session, diary, name_condition("Emma"), source="auto_name")
        days = [START - timedelta(days=d) for d in range(4)]
        drafted = await _entry(db_session, diary)
        db_session.add(EntryRuleMatch(entry_id=drafted.id, rule_id=rule.id))
        await db_session.commit()
        for _ in range(2):
            await _copy(db_session, diary, "Emma swims", start=days[0], entry=drafted)
        others = [await _copy(db_session, diary, "Emma swims", start=d) for d in days[1:]]

        await pick_past_matches(diary.id, synced=True)
        await run_past_picks(diary.id)

        assert [await _entry_of(db_session, e) is not None for e in others] == [True, True, False]


class TestMergeExisting:
    async def test_the_newer_untouched_draft_goes_into_the_older(self, db_session, diary):
        rule = await _add_rule(db_session, diary, ANYTHING)
        older = await _entry(db_session, diary, created_at=START)
        newer = await _entry(db_session, diary, created_at=START + timedelta(minutes=1))
        await _copy(db_session, diary, entry=older)
        copy = await _copy(db_session, diary, entry=newer)
        db_session.add(EntryRuleMatch(entry_id=newer.id, rule_id=rule.id))
        db_session.add(RuleSeriesClaim(rule_id=rule.id, recurring_event_id="s1", entry_id=newer.id))
        await db_session.commit()

        assert await merge_twin_drafts(diary.id) == {newer.id}

        assert await _deleted(db_session, newer)
        assert not await _deleted(db_session, older)
        assert await _entry_of(db_session, copy) == older.id
        matches = (
            await db_session.execute(select(EntryRuleMatch.entry_id, EntryRuleMatch.rule_id))
        ).all()
        assert [tuple(m) for m in matches] == [(older.id, rule.id)]
        claim = (await db_session.execute(select(RuleSeriesClaim.entry_id))).scalar_one()
        assert claim == older.id

    async def test_an_untouched_draft_goes_into_one_a_parent_edited(self, db_session, diary):
        edited = await _entry(
            db_session, diary, body_source="user", created_at=START + timedelta(minutes=5)
        )
        untouched = await _entry(db_session, diary, created_at=START)
        await _copy(db_session, diary, entry=edited)
        await _copy(db_session, diary, entry=untouched)

        assert await merge_twin_drafts(diary.id) == {untouched.id}
        assert not await _deleted(db_session, edited)

    @pytest.mark.parametrize("touched", ["user", "published"])
    async def test_two_entries_a_parent_touched_both_stay(self, db_session, diary, touched):
        kw = {"body_source": "user"} if touched == "user" else {"status": "published"}
        a = await _entry(db_session, diary, **kw)
        b = await _entry(db_session, diary, **kw)
        await _copy(db_session, diary, entry=a)
        await _copy(db_session, diary, entry=b)

        assert await merge_twin_drafts(diary.id) == set()
        assert len(await _live_entries(db_session, diary)) == 2

    async def test_a_draft_with_a_photo_stays(self, db_session, diary):
        older = await _entry(db_session, diary, created_at=START)
        newer = await _entry(db_session, diary, created_at=START + timedelta(minutes=1))
        await _copy(db_session, diary, entry=older)
        await _copy(db_session, diary, entry=newer)
        owner = await db_session.get(User, diary.owner_user_id)
        assert owner is not None
        photo = await make_photo(db_session, user=owner)
        await make_entry_photo(db_session, entry=newer, photo=photo)
        await db_session.commit()

        assert await merge_twin_drafts(diary.id) == set()

    async def test_a_draft_with_another_event_too_stays(self, db_session, diary):
        older = await _entry(db_session, diary, created_at=START)
        newer = await _entry(db_session, diary, created_at=START + timedelta(minutes=1))
        await _copy(db_session, diary, entry=older)
        await _copy(db_session, diary, entry=newer)
        await _copy(db_session, diary, "Piano", entry=newer)

        assert await merge_twin_drafts(diary.id) == set()

    async def test_a_scan_merges_them(self, db_session, diary):
        older = await _entry(db_session, diary, created_at=START)
        newer = await _entry(db_session, diary, created_at=START + timedelta(minutes=1))
        await _copy(db_session, diary, entry=older)
        await _copy(db_session, diary, entry=newer)

        await tasks._scan_diary(str(diary.id))

        assert await _live_entries(db_session, diary) == [older.id]

    @pytest.mark.parametrize(
        "set_by_parent",
        [
            {"location_name": "Grandma's", "location_source": "parent"},
            {"tz_override": "Asia/Tokyo"},
            {"entry_date": START.date() - timedelta(days=1)},
            {"entry_end_date": START.date() + timedelta(days=3)},
        ],
        ids=["place", "time-zone", "date", "end-date"],
    )
    async def test_the_draft_whose_place_time_zone_or_date_a_parent_set_is_kept(
        self, db_session, diary, set_by_parent
    ):
        older = await _entry(db_session, diary, created_at=START)
        newer = await _entry(db_session, diary, created_at=START + timedelta(minutes=1))
        await _copy(db_session, diary, entry=older)
        await _copy(db_session, diary, entry=newer)
        for field, value in set_by_parent.items():
            setattr(newer, field, value)
        await db_session.commit()

        assert await merge_twin_drafts(diary.id) == {older.id}
        assert await _live_entries(db_session, diary) == [newer.id]

    @pytest.mark.parametrize(
        ("status", "stays"), [("waiting", True), ("copying", True), ("cancelled", False)]
    )
    async def test_a_draft_photos_are_being_chosen_for_stays(
        self, db_session, diary, status, stays
    ):
        older = await _entry(db_session, diary, created_at=START)
        newer = await _entry(db_session, diary, created_at=START + timedelta(minutes=1))
        await _copy(db_session, diary, entry=older)
        await _copy(db_session, diary, entry=newer)
        db_session.add(
            PhotoImport(
                user_id=diary.owner_user_id,
                entry_id=newer.id,
                google_session_id="s",
                status=status,
            )
        )
        await db_session.commit()
        assert await merge_twin_drafts(diary.id) == (set() if stays else {newer.id})

    async def test_the_ai_draft_stays_over_an_older_plain_list(self, db_session, diary):
        plain = await _entry(db_session, diary, body_source="fallback", created_at=START)
        written = await _entry(db_session, diary, created_at=START + timedelta(minutes=1))
        await _copy(db_session, diary, entry=plain)
        await _copy(db_session, diary, entry=written)
        assert await merge_twin_drafts(diary.id) == {plain.id}

    async def test_the_kept_entry_looks_up_its_place_again(self, db_session, diary):
        older = await _entry(db_session, diary, created_at=START)
        newer = await _entry(db_session, diary, created_at=START + timedelta(minutes=1))
        await _copy(db_session, diary, entry=older)
        await _copy(db_session, diary, entry=newer, location="1 Pool St, Springfield")
        with patch("app.workers.tasks.queue_location_refresh") as refresh:
            await merge_twin_drafts(diary.id)
        refresh.assert_called_once_with(older.id)


async def _until_waiting(task: asyncio.Task) -> None:
    """Return once *task* waits for a database lock, or has finished."""
    async with get_session_factory()() as watcher, asyncio.timeout(10):
        while not task.done():
            waiting = await watcher.scalar(
                text(
                    "SELECT count(*) FROM pg_stat_activity"
                    " WHERE datname = current_database() AND wait_event_type = 'Lock'"
                )
            )
            await watcher.rollback()  # pg_stat_activity is fixed for a transaction
            if waiting:
                return
            await asyncio.sleep(0.02)


async def _merge_during(db: AsyncSession, diary: Diary) -> set[uuid.UUID]:
    """Merge while *db* holds a change it has not committed; commit it once the merge waits
    for it, or has finished without waiting. Returns what the merge trashed."""
    merge = asyncio.create_task(merge_twin_drafts(diary.id))
    await _until_waiting(merge)
    await db.commit()
    return await merge


class TestMergeWhileSomethingChanges:
    """What the merge read before its locks may be out of date when it gets them."""

    @pytest.fixture
    async def pair(self, db_session, diary) -> tuple[Entry, Entry, Event]:
        """An edited entry, an untouched duplicate of it, and the edited entry's event."""
        kept = await _entry(db_session, diary, body_source="user", created_at=START)
        duplicate = await _entry(db_session, diary, created_at=START + timedelta(minutes=1))
        kept_event = await _copy(db_session, diary, entry=kept)
        await _copy(db_session, diary, entry=duplicate)
        await db_session.commit()
        return kept, duplicate, kept_event

    async def test_a_photo_added_meanwhile_keeps_the_draft(self, db_session, diary, pair):
        _, duplicate, _ = pair
        owner = await db_session.get(User, diary.owner_user_id)
        photo = await make_photo(db_session, user=owner)
        await db_session.commit()
        await make_entry_photo(db_session, entry=duplicate, photo=photo)

        assert await _merge_during(db_session, diary) == set()
        assert not await _deleted(db_session, duplicate)

    async def test_an_event_joining_meanwhile_keeps_the_draft(self, db_session, diary, pair):
        _, duplicate, _ = pair
        piano = await _copy(db_session, diary, "Piano")
        await db_session.commit()
        piano.entry_id = duplicate.id
        await db_session.flush()

        assert await _merge_during(db_session, diary) == set()
        assert not await _deleted(db_session, duplicate)

    async def test_the_kept_entry_deleted_meanwhile_keeps_the_draft(self, db_session, diary, pair):
        kept, duplicate, _ = pair
        kept.deleted_at = datetime.now(tz=UTC)
        await db_session.flush()

        assert await _merge_during(db_session, diary) == set()
        assert await _live_entries(db_session, diary) == [duplicate.id]

    async def test_the_kept_copy_cancelled_meanwhile_keeps_the_draft(self, db_session, diary, pair):
        kept, duplicate, kept_event = pair
        await release_event_from_entry(db_session, kept_event, photos_count_as_touched=True)
        await db_session.flush()

        assert await _merge_during(db_session, diary) == set()
        assert set(await _live_entries(db_session, diary)) == {kept.id, duplicate.id}

    async def test_nothing_changing_still_merges(self, db_session, diary, pair):
        _, duplicate, _ = pair
        assert await _merge_during(db_session, diary) == {duplicate.id}


class TestSaveOnADraftBeingTrashed:
    """A save that waited while the scan trashed the draft is refused, not lost in the trash."""

    @pytest.mark.parametrize("action", ["edit", "publish", "photo"])
    async def test_is_refused(self, client, db_session, action):
        email = f"twins-save-{action}@example.com"
        r = await client.post(
            "/v1/auth/register",
            json={"ai_agreement": True, "email": email, "password": "Password1!"},
        )
        auth = {"Authorization": f"Bearer {r.json()['access_token']}"}
        made = await client.post("/v1/diaries", json={"name": "D", "timezone": "UTC"}, headers=auth)
        diary = await db_session.get(Diary, uuid.UUID(made.json()["id"]))
        entry = await _entry(db_session, diary)
        owner = await db_session.get(User, diary.owner_user_id)
        photo = await make_photo(db_session, user=owner)
        await db_session.commit()
        entry.deleted_at = datetime.now(tz=UTC)
        await db_session.flush()  # the scan's lock, not committed yet

        url = f"/v1/entries/{entry.id}"
        request = {
            "edit": lambda: client.patch(url, json={"body_markdown": "Mine"}, headers=auth),
            "publish": lambda: client.post(f"{url}/publish", headers=auth),
            "photo": lambda: client.post(
                f"{url}/photos", json={"photo_id": str(photo.id)}, headers=auth
            ),
        }[action]
        save = asyncio.create_task(request())
        await _until_waiting(save)
        assert not save.done(), "the save waits for the scan"
        await db_session.commit()
        assert (await save).status_code == 404
