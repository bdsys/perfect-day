"""Row 121: which published entries are new to a person, and marking them seen."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.models import Diary, DiaryPermission, Entry
from tests.fixtures.factories import make_diary, make_entry, make_user, mark_due_for_hard_delete

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
PASSWORD = "Password1!"  # noqa: S105


async def _share(db, diary, user, role="viewer", seen_at=None) -> None:
    db.add(
        DiaryPermission(
            diary_id=diary.id, user_id=user.id, role=role, entries_seen_at=seen_at
        )
    )
    await db.commit()


async def _published(db, diary, ago: timedelta, **fields) -> Entry:
    e = await make_entry(db, diary, status="published")
    e.published_at = NOW - ago
    for k, v in fields.items():
        setattr(e, k, v)
    await db.commit()
    return e


@pytest.fixture
async def family(client, db_session):
    """An owner on Family, a member (viewer) and the shared diary."""
    owner = await make_user(db_session, subscription_tier="family")
    member = await make_user(db_session)
    diary = await make_diary(db_session, owner)
    await _share(db_session, diary, member)
    return owner, member, diary


async def _new(db, user, now=NOW):
    from app.services.feed import new_entry_ids

    return await new_entry_ids(db, user.id, now)


async def test_published_entry_is_new_for_a_member_not_the_owner(family, db_session):
    owner, member, diary = family
    e = await _published(db_session, diary, timedelta(hours=1))
    assert await _new(db_session, member) == [e.id]
    assert await _new(db_session, owner) == []


async def test_new_ids_are_newest_first_and_counts_are_per_diary(family, db_session):
    from app.services.feed import new_counts

    owner, member, diary = family
    other = await make_diary(db_session, owner, name="Other")
    empty = await make_diary(db_session, owner, name="Empty")
    await _share(db_session, other, member)
    await _share(db_session, empty, member)
    a = await _published(db_session, diary, timedelta(hours=3))
    b = await _published(db_session, other, timedelta(hours=1))
    c = await _published(db_session, diary, timedelta(hours=2))
    assert await _new(db_session, member) == [b.id, c.id, a.id]
    assert await new_counts(db_session, member.id, NOW) == {diary.id: 2, other.id: 1}


@pytest.mark.parametrize("seen_days_ago", [None, 30])
async def test_a_newcomer_or_someone_away_gets_the_last_7_days_only(
    client, db_session, seen_days_ago
):
    owner, member = await make_user(db_session), await make_user(db_session)
    diary = await make_diary(db_session, owner)
    seen = None if seen_days_ago is None else NOW - timedelta(days=seen_days_ago)
    await _share(db_session, diary, member, seen_at=seen)
    inside = await _published(db_session, diary, timedelta(days=7) - timedelta(hours=1))
    await _published(db_session, diary, timedelta(days=7) + timedelta(hours=1))
    assert await _new(db_session, member) == [inside.id]


async def test_seen_clears_it_and_a_later_one_is_new(family, db_session):
    from app.services.feed import mark_seen

    _, member, diary = family
    await _published(db_session, diary, timedelta(hours=2))
    await mark_seen(db_session, member.id, up_to=NOW - timedelta(hours=1))
    assert await _new(db_session, member) == []
    later = await _published(db_session, diary, timedelta(minutes=30))
    assert await _new(db_session, member) == [later.id]


async def test_seen_never_moves_back(family, db_session):
    from app.services.feed import mark_seen

    _, member, diary = family
    await _published(db_session, diary, timedelta(hours=2))
    await mark_seen(db_session, member.id, up_to=NOW)
    await mark_seen(db_session, member.id, up_to=NOW - timedelta(days=1))
    assert await _new(db_session, member) == []


async def test_seen_for_one_diary_leaves_the_other(family, db_session):
    from app.services.feed import mark_seen

    owner, member, diary = family
    other = await make_diary(db_session, owner, name="Other")
    await _share(db_session, other, member)
    await _published(db_session, diary, timedelta(hours=1))
    kept = await _published(db_session, other, timedelta(hours=1))
    await mark_seen(db_session, member.id, up_to=NOW, diary_id=diary.id)
    assert await _new(db_session, member) == [kept.id]


async def test_seen_leaves_other_people_alone(family, db_session):
    from app.services.feed import mark_seen

    _, member, diary = family
    aunt = await make_user(db_session)
    await _share(db_session, diary, aunt)
    e = await _published(db_session, diary, timedelta(hours=1))
    await mark_seen(db_session, member.id, up_to=NOW)
    assert await _new(db_session, aunt) == [e.id]


async def test_drafts_trash_and_deleted_diaries_are_never_new(client, db_session):
    owner = await make_user(db_session, subscription_tier="family")
    editor = await make_user(db_session)
    diary = await make_diary(db_session, owner)
    gone = await make_diary(db_session, owner, name="Gone")
    await _share(db_session, diary, editor, role="editor")
    await _share(db_session, gone, editor, role="editor")
    await make_entry(db_session, diary)  # a draft
    await _published(db_session, diary, timedelta(hours=1), deleted_at=NOW)
    await _published(db_session, gone, timedelta(hours=1))
    (await db_session.get(Diary, gone.id)).deleted_at = NOW
    await db_session.commit()
    assert await _new(db_session, editor) == []


async def test_editor_does_not_see_their_own_as_new(client, db_session):
    owner = await make_user(db_session, subscription_tier="family")
    editor = await make_user(db_session)
    diary = await make_diary(db_session, owner)
    await _share(db_session, diary, editor, role="editor")
    hour = timedelta(hours=1)
    await _published(db_session, diary, hour, published_by_user_id=editor.id)
    await _published(
        db_session, diary, hour, created_by_user_id=editor.id, published_by_user_id=owner.id
    )
    theirs = await _published(db_session, diary, hour, published_by_user_id=owner.id)
    assert await _new(db_session, editor) == [theirs.id]


async def test_publishing_records_who_and_republishing_is_new_again(family, client, db_session):
    from app.services.feed import mark_seen

    owner, member, diary = family
    login = await client.post(
        "/v1/auth/login", json={"email": owner.email, "password": PASSWORD}
    )
    auth = {"Authorization": f"Bearer {login.json()['access_token']}"}
    entry = await make_entry(db_session, diary)
    assert (
        await client.post(f"/v1/entries/{entry.id}/publish", headers=auth)
    ).status_code == 200
    await db_session.refresh(entry)
    assert entry.published_by_user_id == owner.id

    now = datetime.now(UTC)
    await mark_seen(db_session, member.id, up_to=now)
    assert await _new(db_session, member, now) == []
    await client.post(f"/v1/entries/{entry.id}/unpublish", headers=auth)
    await client.post(f"/v1/entries/{entry.id}/publish", headers=auth)
    assert await _new(db_session, member, datetime.now(UTC)) == [entry.id]


async def test_publisher_account_deleted_keeps_the_entry(
    client, db_session, s3_client, photos_bucket
):
    from app.workers.hard_delete import hard_delete_user

    owner = await make_user(db_session, subscription_tier="family")
    editor = await make_user(db_session)
    diary = await make_diary(db_session, owner)
    await _share(db_session, diary, editor, role="editor", seen_at=NOW)
    e = await _published(db_session, diary, timedelta(hours=1), published_by_user_id=editor.id)
    await mark_due_for_hard_delete(db_session, editor)
    await hard_delete_user(editor.id)
    await db_session.refresh(e)
    assert e.status == "published"
    assert e.published_by_user_id is None
