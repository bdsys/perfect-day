"""Row 169: which drafts may share themselves, and why another waits."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, select, update

from app.models import (
    DiaryPermission,
    EntryPhoto,
    EntryRuleMatch,
    EntrySelfShare,
    EntryTag,
    Event,
    Photo,
)
from app.services.ai_draft_jobs import add_job
from app.services.self_share import with_sharing
from tests.fixtures.factories import make_diary, make_event, make_user
from tests.integration.self_share_helpers import (
    add_photo,
    make_rule,
    make_zoo,
    ready_draft,
    state_of,
)


@pytest.fixture
async def zoo(client, db_session):
    return await make_zoo(db_session)


async def test_a_ready_draft_will_be_shared_with_everyone_in_the_diary(db_session, zoo):
    got = await state_of(db_session, zoo)
    assert (got.state, got.reason, got.shares_at, got.people) == ("scheduled", None, None, 2)


async def _kept(db, zoo):
    db.add(EntrySelfShare(entry_id=zoo.entry.id, stopped_at=datetime.now(UTC)))


async def _older(db, zoo):
    zoo.rule.options = with_sharing({}, "auto", datetime.now(UTC) + timedelta(minutes=1))


async def _read_only(db, zoo):
    zoo.sam.subscription_tier = "free"  # one diary: the one owned longest
    await db.commit()
    first = await make_diary(db, zoo.sam, name="First")
    first.owned_since = datetime.now(UTC) - timedelta(days=900)


async def _leaving(db, zoo):
    zoo.sam.deleted_at = datetime.now(UTC)


async def _private(db, zoo):
    row = await db.scalar(select(Event).where(Event.entry_id == zoo.entry.id))
    row.payload = {**row.payload, "visibility": "private"}


async def _unread(db, zoo):
    row = await db.scalar(select(Event).where(Event.entry_id == zoo.entry.id))
    row.payload = {k: v for k, v in row.payload.items() if k != "visibility"}


async def _private_copy(db, zoo):
    """The same happening in the other parent's calendar; it isn't put on the entry."""
    row = await db.scalar(select(Event).where(Event.entry_id == zoo.entry.id))
    await make_event(
        db,
        diary_id=zoo.diary.id,
        occurred_at=row.occurred_at,
        payload={**row.payload, "visibility": "private"},
    )


async def _event_gone(db, zoo):
    await db.execute(delete(Event).where(Event.entry_id == zoo.entry.id))


async def _nobody(db, zoo):
    await db.execute(delete(DiaryPermission).where(DiaryPermission.diary_id == zoo.diary.id))


async def _before_people(db, zoo):
    """Everybody in the diary joined after the photo."""
    await db.execute(
        update(DiaryPermission)
        .where(DiaryPermission.diary_id == zoo.diary.id)
        .values(created_at=datetime.now(UTC) + timedelta(minutes=1))
    )


async def _tagged(db, zoo):
    friend = await make_user(db, display_name="Kate")
    db.add(EntryTag(entry_id=zoo.entry.id, user_id=friend.id, tagged_by_user_id=zoo.sam.id))


async def _writing(db, zoo):
    await add_job(db, zoo.entry.id)


async def _no_text(db, zoo):
    zoo.entry.body_markdown = "  "


async def _only_a_list(db, zoo):
    zoo.entry.body_source = "fallback"


async def _words(db, zoo):
    zoo.entry.flagged_tokens = ["Oliver"]


async def _suggestion(db, zoo):
    zoo.entry.suggested_body_markdown = "Another version."


async def _no_photo(db, zoo):
    await db.execute(delete(EntryPhoto).where(EntryPhoto.entry_id == zoo.entry.id))


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (_kept, "kept"),
        (_older, "older"),
        (_read_only, "read_only"),
        (_leaving, "read_only"),
        (_private, "private"),
        (_unread, "private"),
        (_private_copy, "private"),
        (_event_gone, "event_gone"),
        (_nobody, "nobody"),
        (_before_people, "before_people"),
        (_tagged, "tagged"),
        (_writing, "writing"),
        (_no_text, "no_story"),
        (_only_a_list, "no_story"),
        (_words, "words"),
        (_suggestion, "suggestion"),
        (_no_photo, "no_photo"),
    ],
)
async def test_one_thing_alone_holds_it_back(db_session, zoo, change, reason):
    await change(db_session, zoo)
    await db_session.commit()
    got = await state_of(db_session, zoo)
    assert (got.state, got.reason, got.shares_at) == ("waiting", reason, None)


async def test_a_photo_is_asked_for_only_when_nothing_else_is_missing(db_session, zoo):
    await _no_photo(db_session, zoo)
    await _words(db_session, zoo)
    await db_session.commit()
    assert (await state_of(db_session, zoo)).reason == "words"


async def test_only_a_photo_by_somebody_who_may_edit_counts(db_session, zoo):
    draft = await ready_draft(db_session, zoo.diary, zoo.rule, None)
    await add_photo(db_session, draft, zoo.mary)
    await add_photo(db_session, draft, None)
    assert (await state_of(db_session, zoo, draft)).reason == "no_photo"
    of_ed = await add_photo(db_session, draft, zoo.ed)
    assert (await state_of(db_session, zoo, draft)).state == "scheduled"
    photo = await db_session.get(Photo, of_ed.photo_id)
    photo.deleted_at = datetime.now(UTC)
    await db_session.commit()
    assert (await state_of(db_session, zoo, draft)).reason == "no_photo"


async def test_an_editor_the_plan_no_longer_allows_does_not_count(db_session, zoo):
    draft = await ready_draft(db_session, zoo.diary, zoo.rule, zoo.ed)
    assert (await state_of(db_session, zoo, draft)).state == "scheduled"
    zoo.sam.subscription_tier = "free"
    await db_session.commit()
    assert (await state_of(db_session, zoo, draft)).reason == "no_photo"


@pytest.mark.parametrize("other", ["ask", "draft"])
async def test_the_more_careful_of_two_rules_wins(db_session, zoo, other):
    second = await make_rule(db_session, zoo.diary, other)
    db_session.add(EntryRuleMatch(entry_id=zoo.entry.id, rule_id=second.id))
    await db_session.commit()
    assert (await state_of(db_session, zoo)).state == "off"


async def test_a_rule_that_is_off_counts_as_ask(db_session, zoo):
    zoo.rule.enabled = False
    await db_session.commit()
    assert (await state_of(db_session, zoo)).state == "off"


@pytest.mark.parametrize("made", ["manual", "calendar_pick"])
async def test_what_a_person_made_never_shares_itself(db_session, zoo, made):
    zoo.entry.creation_source = made
    await db_session.commit()
    assert (await state_of(db_session, zoo)).state == "off"


async def test_an_entry_without_a_rule_any_more_is_left_alone(db_session, zoo):
    await db_session.delete(zoo.rule)
    await db_session.commit()
    assert (await state_of(db_session, zoo)).state == "off"


async def test_a_tagged_member_of_the_diary_is_nobody_new(db_session, zoo):
    db_session.add(
        EntryTag(entry_id=zoo.entry.id, user_id=zoo.mary.id, tagged_by_user_id=zoo.sam.id)
    )
    await db_session.commit()
    assert (await state_of(db_session, zoo)).state == "scheduled"
