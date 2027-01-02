"""Row 169: when a draft shares itself, what starts its 24 hours again, and what stops it."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select

from app.models import AutoCreationRule, Entry, EntrySelfShare, EntryTag, User
from app.services import self_share
from app.services.self_share import look_at, looks_due, with_sharing
from app.workers.beat_tasks import _share_entries
from app.workers.utils import db_session as worker_session
from tests.integration.self_share_helpers import add_photo, make_zoo, ready_draft
from tests.integration.talk_helpers import auth, share

T0 = datetime.now(UTC)
DAY = timedelta(hours=24)
MINUTE = timedelta(minutes=1)


@pytest.fixture
async def zoo(client, db_session):
    return await make_zoo(db_session)


async def _look(zoo, now: datetime, entry: Entry | None = None) -> str | None:
    """As the task does: only at what is due for a look, in a session of its own."""
    wanted = (entry or zoo.entry).id
    async with worker_session() as db:
        if wanted not in await looks_due(db):
            return None
        return await look_at(db, wanted, now)


async def _clock(db, entry) -> EntrySelfShare | None:
    return await db.get(EntrySelfShare, entry.id, populate_existing=True)


async def _status(db, entry) -> str:
    await db.refresh(entry)
    return entry.status


async def test_it_goes_out_after_24_hours_and_not_a_minute_before(db_session, zoo):
    assert await _look(zoo, T0) == "started"
    assert (await _clock(db_session, zoo.entry)).shares_at == T0 + DAY
    assert await _look(zoo, T0 + DAY - MINUTE) is None
    assert await _status(db_session, zoo.entry) == "draft"
    assert await _look(zoo, T0 + DAY) == "shared"
    await db_session.refresh(zoo.entry)
    assert zoo.entry.status == "published"
    assert zoo.entry.published_at == T0 + DAY
    assert zoo.entry.published_by_user_id is None
    clock = await _clock(db_session, zoo.entry)
    assert (clock.shared_at, clock.shared_with) == (T0 + DAY, 2)
    assert await _look(zoo, T0 + 2 * DAY) is None


async def test_the_family_finds_it_in_the_feed_as_new(client, db_session, zoo):
    await _look(zoo, T0 - DAY)
    assert await _look(zoo, T0) == "shared"
    for who in (zoo.mary, zoo.ed):
        feed = (await client.get("/v1/feed", headers=auth(who))).json()
        assert [e["title"] for e in feed["entries"]] == ["Zoo with Grandma"]


async def _edit(db, zoo):
    zoo.entry.body_markdown = "We saw the tigers."


async def _photo(db, zoo):
    await add_photo(db, zoo.entry, zoo.ed)


async def _tag(db, zoo):
    db.add(EntryTag(entry_id=zoo.entry.id, user_id=zoo.mary.id, tagged_by_user_id=zoo.sam.id))


@pytest.mark.parametrize("change", [_edit, _photo, _tag])
async def test_a_change_starts_a_full_24_hours_again(db_session, zoo, change):
    await _look(zoo, T0)
    await change(db_session, zoo)
    await db_session.commit()
    # Even when the change came in the last minute, and nobody looked in between.
    assert await _look(zoo, T0 + DAY) == "started"
    clock = await _clock(db_session, zoo.entry)
    assert (clock.shares_at, clock.started_at) == (T0 + 2 * DAY, T0)
    assert await _look(zoo, T0 + 2 * DAY) == "shared"


async def test_the_place_arriving_changes_nothing(db_session, zoo):
    await _look(zoo, T0)
    zoo.entry.location_name, zoo.entry.location_source = "Oak Park", "event"
    await db_session.commit()
    assert await _look(zoo, T0 + DAY) == "shared"


async def test_what_stops_being_true_clears_the_clock(db_session, zoo):
    await _look(zoo, T0)
    zoo.entry.flagged_tokens = ["Oliver"]
    await db_session.commit()
    assert await _look(zoo, T0 + timedelta(hours=1)) == "cleared"
    assert await _look(zoo, T0 + DAY) is None
    zoo.entry.flagged_tokens = []
    await db_session.commit()
    later = T0 + 3 * DAY
    assert await _look(zoo, later) == "started"
    clock = await _clock(db_session, zoo.entry)
    assert (clock.started_at, clock.shares_at) == (later, later + DAY)


@pytest.mark.parametrize("what", ["entry", "diary"])
async def test_back_from_the_trash_it_has_24_hours_again(db_session, zoo, what):
    await _look(zoo, T0)
    thing = getattr(zoo, what)
    thing.deleted_at = T0
    await db_session.commit()
    assert await _look(zoo, T0 + 2 * DAY) == "cleared"
    thing.deleted_at = None
    await db_session.commit()
    assert await _look(zoo, T0 + 3 * DAY) == "started"


async def test_old_drafts_stay_when_a_rule_becomes_automatic(db_session, zoo):
    zoo.rule.options = with_sharing({}, "ask", T0)
    old = [await ready_draft(db_session, zoo.diary, zoo.rule, zoo.sam) for _ in range(3)]
    zoo.rule.options = with_sharing(zoo.rule.options, "auto", datetime.now(UTC))
    await db_session.commit()
    async with worker_session() as db:
        assert await looks_due(db) == []
    new = await ready_draft(db_session, zoo.diary, zoo.rule, zoo.sam)
    async with worker_session() as db:
        assert await looks_due(db) == [new.id]
    assert {await _status(db_session, e) for e in old} == {"draft"}


async def test_a_published_entry_is_left_alone(client, db_session, zoo):
    await _look(zoo, T0)
    r = await client.post(f"/v1/entries/{zoo.entry.id}/publish", headers=auth(zoo.sam))
    assert r.status_code == 200
    assert await _look(zoo, T0 + DAY) is None
    await db_session.refresh(zoo.entry)
    assert zoo.entry.published_by_user_id == zoo.sam.id


# --- stopping ---------------------------------------------------------------------------


async def _stop(client, zoo, who):
    return await client.post(f"/v1/entries/{zoo.entry.id}/self-share/stop", headers=auth(who))


@pytest.mark.parametrize("who", ["sam", "ed"])
async def test_keep_as_draft_is_for_good(client, db_session, zoo, who):
    await _look(zoo, T0)
    r = await _stop(client, zoo, getattr(zoo, who))
    assert r.status_code == 200, r.text
    assert (r.json()["state"], r.json()["reason"]) == ("waiting", "kept")
    assert (await _clock(db_session, zoo.entry)).stopped_by_user_id == getattr(zoo, who).id
    await _photo(db_session, zoo)
    assert await _look(zoo, T0 + 2 * DAY) is None
    assert await _status(db_session, zoo.entry) == "draft"


async def test_it_can_be_kept_before_the_clock_started(client, zoo):
    assert (await _stop(client, zoo, zoo.sam)).status_code == 200
    assert await _look(zoo, T0) is None


async def test_a_viewer_cannot_tell_there_is_something_to_stop(client, zoo):
    assert (await _stop(client, zoo, zoo.mary)).status_code == 404


async def test_too_late_says_so(client, db_session, zoo):
    await _look(zoo, T0 - DAY)
    await _look(zoo, T0)
    r = await _stop(client, zoo, zoo.sam)
    assert (r.status_code, r.json()["error"]["message"]) == (409, "already_shared")
    assert await _status(db_session, zoo.entry) == "published"


@pytest.mark.parametrize("by_itself", [True, False])
async def test_unpublished_it_never_shares_itself_again(client, db_session, zoo, by_itself):
    if by_itself:
        await _look(zoo, T0 - DAY)
        await _look(zoo, T0)
    else:
        await client.post(f"/v1/entries/{zoo.entry.id}/publish", headers=auth(zoo.sam))
    r = await client.post(f"/v1/entries/{zoo.entry.id}/unpublish", headers=auth(zoo.sam))
    assert r.status_code == 200, r.text
    assert await _look(zoo, T0 + 5 * DAY) is None
    assert await _status(db_session, zoo.entry) == "draft"


async def test_a_stop_in_the_same_moment_wins(db_session, zoo):
    await _look(zoo, T0)
    async with worker_session() as person, worker_session() as task:
        await person.execute(
            select(Entry.id).where(Entry.id == zoo.entry.id).with_for_update(key_share=True)
        )
        looking = asyncio.create_task(look_at(task, zoo.entry.id, T0 + DAY))
        await asyncio.sleep(0.3)
        assert not looking.done()
        await self_share.stop(person, zoo.entry.id, zoo.sam.id, T0 + DAY)
        await person.commit()
        assert await looking != "shared"
    assert await _status(db_session, zoo.entry) == "draft"


async def test_a_rule_changed_in_the_same_moment_wins(db_session, zoo):
    await _look(zoo, T0)
    async with worker_session() as person, worker_session() as task:
        rule = await person.get(AutoCreationRule, zoo.rule.id, with_for_update={"key_share": True})
        rule.options = with_sharing(rule.options, "ask", T0 + DAY)
        await person.flush()
        looking = asyncio.create_task(look_at(task, zoo.entry.id, T0 + DAY))
        await asyncio.sleep(0.3)
        assert not looking.done()
        await person.commit()
        assert await looking == "cleared"
    assert await _status(db_session, zoo.entry) == "draft"


# --- the task ---------------------------------------------------------------------------


async def test_the_task_shares_what_is_due_and_one_failure_stops_no_other(
    db_session, zoo, monkeypatch
):
    other = await ready_draft(db_session, zoo.diary, zoo.rule, zoo.sam)
    await _share_entries()
    db = db_session
    assert await db.scalar(select(func.count()).select_from(EntrySelfShare)) == 2
    for row in (await db.scalars(select(EntrySelfShare))).all():
        row.shares_at = datetime.now(UTC) - MINUTE
    await db.commit()
    real = self_share.look_at

    async def failing(db, entry_id, now=None):
        if entry_id == zoo.entry.id:
            raise RuntimeError("no")
        return await real(db, entry_id, now)

    monkeypatch.setattr(self_share, "look_at", failing)
    await _share_entries()
    assert await _status(db, zoo.entry) == "draft"
    assert await _status(db, other) == "published"


async def test_after_a_restore_automatic_rules_ask(db_session, zoo):
    """One may have been turned off since the night of the backup."""
    await self_share.stop_all(db_session, T0)
    await db_session.commit()
    await db_session.refresh(zoo.rule)
    assert zoo.rule.sharing == "ask"
    assert "sharing_since" not in zoo.rule.options


async def test_after_a_restore_nothing_goes_out_by_itself(db_session, zoo):
    await _look(zoo, T0)
    waiting = await ready_draft(db_session, zoo.diary, zoo.rule, None)
    await self_share.stop_all(db_session, T0)
    await db_session.commit()
    await _photo(db_session, zoo)
    await add_photo(db_session, waiting, zoo.sam)
    async with worker_session() as db:
        assert await looks_due(db) == []
    # Its rule asks now, until somebody makes it automatic again.
    made_after = await ready_draft(db_session, zoo.diary, zoo.rule, zoo.sam)
    assert await _look(zoo, T0, made_after) is None


async def test_a_photo_from_before_anybody_was_there_starts_nothing(client, db_session):
    """Months of drafts must not all go out the day after Grandma joins."""
    from tests.fixtures.factories import make_diary, make_user
    from tests.integration.self_share_helpers import make_rule

    sam: User = await make_user(db_session)
    diary = await make_diary(db_session, sam)
    entry = await ready_draft(db_session, diary, await make_rule(db_session, diary), sam)
    async with worker_session() as db:
        assert await look_at(db, entry.id, T0) is None
    await share(db_session, diary, await make_user(db_session))
    async with worker_session() as db:
        assert await look_at(db, entry.id, T0) is None
    await add_photo(db_session, entry, sam)
    async with worker_session() as db:
        assert await look_at(db, entry.id, T0) == "started"


async def test_much_too_late_it_gets_a_new_day(db_session, zoo):
    """The server was off when the time came: nobody could see the banner or stop it."""
    await _look(zoo, T0)
    late = T0 + 3 * DAY
    assert await _look(zoo, late) == "started"
    clock = await _clock(db_session, zoo.entry)
    assert (clock.shares_at, clock.started_at) == (late + DAY, late)
    assert await _status(db_session, zoo.entry) == "draft"
    assert await _look(zoo, late + DAY + 30 * MINUTE) == "shared"


async def test_published_by_a_person_its_clock_is_gone(client, db_session, zoo):
    await _look(zoo, T0)
    r = await client.post(f"/v1/entries/{zoo.entry.id}/publish", headers=auth(zoo.sam))
    assert r.status_code == 200
    clock = await _clock(db_session, zoo.entry)
    assert (clock.shares_at, clock.started_at, clock.stopped_at) == (None, None, None)


async def test_trashed_and_back_between_two_looks_it_has_24_hours_again(client, db_session, zoo):
    await _look(zoo, T0)
    url = f"/v1/entries/{zoo.entry.id}"
    assert (await client.delete(url, headers=auth(zoo.sam))).status_code == 204
    assert (await client.post(f"{url}/restore", headers=auth(zoo.sam))).status_code == 200
    assert await _look(zoo, T0 + DAY) == "started"


async def test_another_event_starts_it_again(db_session, zoo):
    """One of its events was cancelled, or joined it: the story may be about something else."""
    from tests.fixtures.factories import make_event

    await _look(zoo, T0)
    await make_event(db_session, entry=zoo.entry)
    await db_session.commit()
    assert await _look(zoo, T0 + DAY) == "started"
