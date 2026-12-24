"""Photos added to an entry that is already published are news to the family."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import event, select, update

from app.core.security import create_access_token
from app.models import DiaryPermission, EntryPhoto
from app.services.feed import NEW_WINDOW, mark_seen
from tests.fixtures.factories import (
    make_diary,
    make_entry,
    make_photo,
    make_user,
    mark_due_for_hard_delete,
)


def _auth(user) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(str(user.id))}"}


async def _share(db, diary, user, role="viewer", seen=None) -> None:
    db.add(
        DiaryPermission(diary_id=diary.id, user_id=user.id, role=role, entries_seen_at=seen)
    )
    await db.commit()


@pytest.fixture
async def family(client, db_session):
    """An owner, a member who has seen everything until a day ago, and their diary."""
    owner = await make_user(db_session, display_name="Sam", subscription_tier="family")
    member = await make_user(db_session, display_name="Mary")
    diary = await make_diary(db_session, owner, name="Nora's Diary")
    await _share(db_session, diary, member, seen=_ago(days=1))
    return owner, member, diary


def _ago(**delta) -> datetime:
    return datetime.now(UTC) - timedelta(**delta)


async def _published(db, diary, at: datetime, **fields):
    entry = await make_entry(db, diary, status="published")
    entry.published_at = at
    for k, v in fields.items():
        setattr(entry, k, v)
    await db.commit()
    return entry


async def _add(db, owner, entry, *, at: datetime | None, by=None, n=1) -> list[uuid.UUID]:
    """*n* photos put on the entry at *at* (None: before this was recorded) by *by*."""
    ids = []
    for _ in range(n):
        photo = await make_photo(db, user=owner)
        db.add(EntryPhoto(entry_id=entry.id, photo_id=photo.id, added_by_user_id=by))
        ids.append(photo.id)
    await db.flush()
    await db.execute(
        update(EntryPhoto)
        .where(EntryPhoto.photo_id.in_(ids))
        .values(added_at=at)
        .execution_options(synchronize_session=False)
    )
    await db.commit()
    return ids


async def _news(client, user) -> dict:
    """What the Feed, the header and the diaries page say is new."""
    feed = (await client.get("/v1/feed", headers=_auth(user))).json()
    summary = (await client.get("/v1/feed/summary", headers=_auth(user))).json()
    diaries = (await client.get("/v1/diaries", headers=_auth(user))).json()
    # The header's number is always the number of cards with a tag.
    assert summary["new_entries"] == len(feed["new_entry_ids"])
    assert summary["new_photo_entries"] == len(feed["new_photo_counts"])
    assert set(feed["new_photo_counts"]) <= set(feed["new_entry_ids"])
    shared = [d for d in diaries if d["role"] != "owner"]
    assert sum(d["new_photos"] for d in shared) == sum(feed["new_photo_counts"].values())
    return {
        "ids": feed["new_entry_ids"],
        "photos": feed["new_photo_counts"],
        "per_diary": {d["id"]: (d["new_entries"], d["new_photos"]) for d in shared},
        "order": [e["id"] for e in feed["entries"]],
    }


async def test_added_photos_are_one_piece_of_news_and_seeing_them_clears_it(
    client, db_session, family
):
    owner, member, diary = family
    old = await _published(db_session, diary, _ago(days=60))
    recent = await _published(db_session, diary, _ago(days=2))
    for minutes in (50, 40, 30, 20):  # one sitting, one photo at a time
        await _add(db_session, owner, old, at=_ago(minutes=minutes), by=owner.id)

    news = await _news(client, member)
    assert news["ids"] == [str(old.id)]
    assert news["photos"] == {str(old.id): 4}
    assert news["per_diary"] == {str(diary.id): (0, 4)}
    assert news["order"] == [str(old.id), str(recent.id)]  # where they will see it

    await mark_seen(db_session, member.id, up_to=datetime.now(UTC))
    news = await _news(client, member)
    assert (news["ids"], news["photos"]) == ([], {})
    assert news["order"] == [str(old.id), str(recent.id)]  # it doesn't jump away again

    await _add(db_session, owner, old, at=datetime.now(UTC), by=owner.id)
    assert (await _news(client, member))["photos"] == {str(old.id): 1}


async def test_photos_from_before_this_was_recorded_are_not_new(client, db_session, family):
    owner, member, diary = family
    first = await _published(db_session, diary, _ago(days=3))
    second = await _published(db_session, diary, _ago(days=2))
    await _add(db_session, owner, first, at=None, n=3)
    news = await _news(client, member)
    assert (news["ids"], news["photos"]) == ([], {})
    assert news["order"] == [str(second.id), str(first.id)]


async def test_an_entry_that_is_itself_new_says_new_once(client, db_session, family):
    owner, member, diary = family
    entry = await _published(db_session, diary, _ago(hours=5))
    await _add(db_session, owner, entry, at=_ago(hours=6), n=2)  # published with these
    await _add(db_session, owner, entry, at=_ago(hours=1), n=2)
    news = await _news(client, member)
    assert (news["ids"], news["photos"]) == ([str(entry.id)], {})
    assert news["per_diary"] == {str(diary.id): (1, 0)}


async def test_photos_an_entry_was_published_with_are_not_news(client, db_session, family):
    owner, member, diary = family
    # Their last look is before both: only what came after publishing counts as added.
    entry = await _published(
        db_session, diary, _ago(hours=5), published_by_user_id=member.id
    )
    await _add(db_session, owner, entry, at=_ago(hours=6), by=owner.id, n=2)
    assert (await _news(client, member))["ids"] == []
    await _add(db_session, owner, entry, at=_ago(hours=4), by=owner.id)
    assert (await _news(client, member))["photos"] == {str(entry.id): 1}


async def test_only_the_last_7_days_count(client, db_session, family):
    owner, _, diary = family
    aunt = await make_user(db_session)
    await _share(db_session, diary, aunt)  # just joined: never looked
    entry = await _published(db_session, diary, _ago(days=60))
    await _add(db_session, owner, entry, at=datetime.now(UTC) - NEW_WINDOW - timedelta(hours=1))
    assert (await _news(client, aunt))["ids"] == []
    await _add(db_session, owner, entry, at=datetime.now(UTC) - NEW_WINDOW + timedelta(hours=1))
    assert (await _news(client, aunt))["photos"] == {str(entry.id): 1}


async def test_removed_photos_do_not_count(client, db_session, family):
    owner, member, diary = family
    newer = await _published(db_session, diary, _ago(days=2))
    entry = await _published(db_session, diary, _ago(days=3))
    detached, deleted = await _add(db_session, owner, entry, at=_ago(hours=1), n=2)
    assert (await _news(client, member))["photos"] == {str(entry.id): 2}
    r = await client.delete(f"/v1/entries/{entry.id}/photos/{detached}", headers=_auth(owner))
    assert r.status_code == 204
    assert (await _news(client, member))["photos"] == {str(entry.id): 1}
    assert (await client.delete(f"/v1/photos/{deleted}", headers=_auth(owner))).status_code == 204
    news = await _news(client, member)
    assert (news["ids"], news["photos"]) == ([], {})
    assert news["order"] == [str(newer.id), str(entry.id)]  # nothing left to show on top


async def test_not_news_to_whoever_added_them(client, db_session, family):
    owner, member, diary = family
    editor = await make_user(db_session)
    await _share(db_session, diary, editor, role="editor", seen=_ago(days=1))
    entry = await _published(db_session, diary, _ago(days=3))
    photo = await make_photo(db_session, user=editor)
    await db_session.commit()
    r = await client.post(
        f"/v1/entries/{entry.id}/photos", json={"photo_id": str(photo.id)}, headers=_auth(editor)
    )
    assert r.status_code == 201, r.text
    link = await db_session.scalar(select(EntryPhoto).where(EntryPhoto.photo_id == photo.id))
    assert link.added_by_user_id == editor.id
    assert link.added_at is not None
    assert (await _news(client, editor))["ids"] == []
    assert (await _news(client, member))["photos"] == {str(entry.id): 1}


async def test_drafts_trash_and_strangers_learn_nothing(client, db_session, family):
    owner, member, diary = family
    stranger = await make_user(db_session)
    draft = await make_entry(db_session, diary)
    trashed = await _published(db_session, diary, _ago(days=3), deleted_at=datetime.now(UTC))
    shown = await _published(db_session, diary, _ago(days=3))
    for entry in (draft, trashed, shown):
        await _add(db_session, owner, entry, at=_ago(hours=1), by=owner.id)
    assert (await _news(client, member))["photos"] == {str(shown.id): 1}
    assert (await _news(client, stranger))["ids"] == []
    assert (await _news(client, owner))["ids"] == []

    # Taken back to a draft: gone from the news. Published again: the entry is new, once.
    r = await client.post(f"/v1/entries/{shown.id}/unpublish", headers=_auth(owner))
    assert r.status_code == 200
    assert (await _news(client, member))["ids"] == []
    await client.post(f"/v1/entries/{shown.id}/publish", headers=_auth(owner))
    news = await _news(client, member)
    assert (news["ids"], news["photos"]) == ([str(shown.id)], {})


async def test_pages_have_no_repeats_or_gaps_when_photos_reorder_them(
    client, db_session, family
):
    owner, member, diary = family
    entries = [await _published(db_session, diary, _ago(days=n + 1)) for n in range(7)]
    await _add(db_session, owner, entries[5], at=_ago(hours=2))
    await _add(db_session, owner, entries[3], at=_ago(hours=1))
    want = [entries[i] for i in (3, 5, 0, 1, 2, 4, 6)]
    got, cursor = [], None
    while True:
        params = {"limit": 2, **({"cursor": cursor} if cursor else {})}
        r = await client.get("/v1/feed", params=params, headers=_auth(member))
        assert r.status_code == 200, r.text
        got += [e["id"] for e in r.json()["entries"]]
        cursor = r.json()["next_cursor"]
        if cursor is None:
            break
        assert (r.json()["new_photo_counts"] is None) is (len(got) > 2)
    assert got == [str(e.id) for e in want]


async def test_the_number_of_queries_does_not_grow(client, db_session, family):
    import app.core.database as db_module

    owner, member, diary = family

    async def queries() -> list[int]:
        counts = []
        for path in ("/v1/feed", "/v1/feed/summary", "/v1/diaries"):
            n = 0

            def count(*_):
                nonlocal n
                n += 1

            engine = db_module._engine.sync_engine
            event.listen(engine, "before_cursor_execute", count)
            try:
                r = await client.get(path, headers=_auth(member))
            finally:
                event.remove(engine, "before_cursor_execute", count)
            assert r.status_code == 200
            counts.append(n)
        return counts

    entry = await _published(db_session, diary, _ago(days=3))
    await _add(db_session, owner, entry, at=_ago(hours=1))
    few = await queries()
    for i in range(4):
        other = await make_diary(db_session, owner, name=f"Diary {i}")
        await _share(db_session, other, member, seen=_ago(days=1))
        entry = await _published(db_session, other, _ago(days=3))
        await _add(db_session, owner, entry, at=_ago(hours=1), n=3)
    assert await queries() == few


async def test_the_photos_outlive_whoever_added_them(
    client, db_session, family, s3_client, photos_bucket
):
    from app.workers.hard_delete import hard_delete_user

    owner, member, diary = family
    editor = await make_user(db_session)
    await _share(db_session, diary, editor, role="editor")
    entry = await _published(db_session, diary, _ago(days=3))
    # A guest's photo an editor added: it belongs to the diary's owner.
    (photo_id,) = await _add(db_session, owner, entry, at=_ago(hours=1), by=editor.id)
    await mark_due_for_hard_delete(db_session, editor)
    await hard_delete_user(editor.id)
    left = await db_session.scalar(
        select(EntryPhoto.added_by_user_id).where(EntryPhoto.photo_id == photo_id)
    )
    assert left is None
    assert (await _news(client, member))["photos"] == {str(entry.id): 1}


async def test_the_round_up_email_leaves_them_out(client, db_session, family):
    """It counts entries a person hasn't seen; they have seen this one."""
    from app.services.email.roundup import lines_for

    owner, member, diary = family
    entry = await _published(db_session, diary, _ago(days=3))
    await _add(db_session, owner, entry, at=_ago(hours=1), n=4)
    assert await lines_for(db_session, member, datetime.now(UTC)) == []


async def test_photos_on_an_entry_just_for_us_are_news_to_editors_only(client, db_session, family):
    owner, member, diary = family
    editor = await make_user(db_session, display_name="Uma")
    await _share(db_session, diary, editor, role="editor", seen=_ago(days=1))
    entry = await _published(db_session, diary, _ago(days=30), status="just_us")
    await _add(db_session, owner, entry, at=_ago(hours=1), by=owner.id, n=2)

    async def told(who) -> tuple[int, int, int, dict]:
        summary = (await client.get("/v1/feed/summary", headers=_auth(who))).json()
        [listed] = (await client.get("/v1/diaries", headers=_auth(who))).json()
        feed = (await client.get("/v1/feed", headers=_auth(who))).json()
        counts = (summary["new_entries"], summary["new_photo_entries"], listed["new_photos"])
        return *counts, feed["new_photo_counts"]

    assert await told(editor) == (1, 1, 2, {str(entry.id): 2})
    assert await told(member) == (0, 0, 0, {})

    # Shared with everyone: the whole entry is news, not two photos of one they never saw.
    r = await client.put(
        f"/v1/entries/{entry.id}/audience", json={"audience": "everyone"}, headers=_auth(owner)
    )
    assert r.status_code == 200, r.text
    assert await told(member) == (1, 0, 0, {})
