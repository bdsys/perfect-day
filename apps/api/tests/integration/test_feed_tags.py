"""Row 148: entries someone is tagged in, in the Feed of a person who isn't in the diary."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from sqlalchemy import select, update

from app.models import DiaryPermission, EntryPhoto, EntryTag
from tests.fixtures.factories import make_diary, make_entry_photo
from tests.integration.photo_helpers import jpeg_with_exif, upload_photo
from tests.integration.talk_helpers import ago, auth, comment, make_family, published, share


@pytest.fixture
async def f(client, db_session):
    return await make_family(db_session)


async def tag(db, entry, who, by, *, at=None) -> None:
    db.add(
        EntryTag(
            entry_id=entry.id,
            user_id=who.id,
            tagged_by_user_id=by.id,
            created_at=at or datetime.now(UTC),
        )
    )
    await db.commit()


async def feed(client, who, **params) -> dict:
    r = await client.get("/v1/feed", params=params, headers=auth(who))
    assert r.status_code == 200, r.text
    return r.json()


async def summary(client, who) -> dict:
    return (await client.get("/v1/feed/summary", headers=auth(who))).json()


async def seen(client, who, as_of) -> None:
    r = await client.post("/v1/feed/seen", json={"up_to": as_of}, headers=auth(who))
    assert r.status_code == 204


async def test_it_is_there_without_the_diary(client, db_session, f):
    await comment(db_session, f.entry, f.mary)
    await tag(db_session, f.entry, f.eve, f.owner)
    page = await feed(client, f.eve)
    (card,) = page["entries"]
    assert card["id"] == str(f.entry.id)
    assert (card["diary_id"], card["diary_name"], card["child_age"]) == (None, None, None)
    assert (card["owner"]["name"], card["tagged"], card["comment_count"]) == ("Sam", True, 1)
    assert card["tagged_names"] == ["Eve"]
    # No diary is: what the Feed says to people in one isn't for her.
    assert page["has_shared_diaries"] is False
    assert (await summary(client, f.eve))["home"] == "/feed"


async def test_someone_in_the_diary_gets_it_once_and_as_before(client, db_session, f):
    before = (await feed(client, f.mary))["entries"]
    await tag(db_session, f.entry, f.mary, f.owner)
    after = (await feed(client, f.mary))["entries"]
    assert before[0].pop("tagged_names") == []
    assert after[0].pop("tagged_names") == ["Mary"]
    assert after == before
    assert after[0]["tagged"] is False
    # Nor does the owner find their own entry in their Feed because somebody is tagged.
    assert (await feed(client, f.owner))["entries"] == []


async def test_an_old_entry_is_placed_and_new_when_it_was_opened(client, db_session, f):
    """Published long ago and tagged now: at the top, above a newer entry of a diary Eve is
    in, and new until she has seen it."""
    hers = await make_diary(db_session, f.ana, name="Leo's Diary")
    await share(db_session, hers, f.eve)
    newer = await published(db_session, hers, "Zoo", at=ago(hours=2))
    f.entry.published_at = ago(days=60)
    await tag(db_session, f.entry, f.eve, f.owner, at=ago(hours=1))
    page = await feed(client, f.eve)
    assert [e["id"] for e in page["entries"]] == [str(f.entry.id), str(newer.id)]
    assert set(page["new_entry_ids"]) == {str(f.entry.id), str(newer.id)}
    assert (await summary(client, f.eve))["new_entries"] == 2
    # One at a time finds the same two.
    first = await feed(client, f.eve, limit=1)
    second = await feed(client, f.eve, limit=1, cursor=first["next_cursor"])
    assert [e["id"] for e in first["entries"] + second["entries"]] == [
        e["id"] for e in page["entries"]
    ]
    assert second["next_cursor"] is None
    await seen(client, f.eve, page["as_of"])
    assert (await feed(client, f.eve))["new_entry_ids"] == []
    assert (await summary(client, f.eve))["new_entries"] == 0


async def test_a_draft_is_new_when_it_is_published(client, db_session, f):
    f.entry.status, f.entry.published_at = "draft", None
    await tag(db_session, f.entry, f.eve, f.owner, at=ago(days=20))
    page = await feed(client, f.eve)
    assert (page["entries"], page["new_entry_ids"]) == ([], [])
    assert page["has_shared_diaries"] is False
    await seen(client, f.eve, page["as_of"])
    r = await client.post(f"/v1/entries/{f.entry.id}/publish", json={}, headers=auth(f.owner))
    assert r.status_code == 200, r.text
    assert (await feed(client, f.eve))["new_entry_ids"] == [str(f.entry.id)]


async def test_photos_added_later_are_new_and_those_there_already_are_not(client, db_session, f):
    async def add(at) -> None:
        body = jpeg_with_exif() + uuid.uuid4().bytes
        photo = SimpleNamespace(id=await upload_photo(client, auth(f.owner), body))
        await make_entry_photo(db_session, entry=f.entry, photo=photo)
        await db_session.execute(
            update(EntryPhoto).where(EntryPhoto.photo_id == photo.id).values(added_at=at)
        )
        await db_session.commit()

    f.entry.published_at = ago(days=6)
    await add(ago(days=5))
    await tag(db_session, f.entry, f.eve, f.owner, at=ago(days=4))
    page = await feed(client, f.eve)
    assert (page["new_entry_ids"], page["new_photo_counts"]) == ([str(f.entry.id)], {})
    await seen(client, f.eve, ago(days=3).isoformat())
    assert (await feed(client, f.eve))["new_entry_ids"] == []
    await add(ago(days=2))
    page = await feed(client, f.eve)
    assert page["new_entry_ids"] == [str(f.entry.id)]
    assert page["new_photo_counts"] == {str(f.entry.id): 1}
    told = await summary(client, f.eve)
    assert (told["new_entries"], told["new_photo_entries"]) == (1, 1)


async def test_seen_never_goes_back(client, db_session, f):
    f.entry.published_at = ago(days=6)
    await tag(db_session, f.entry, f.eve, f.owner, at=ago(hours=2))
    await seen(client, f.eve, ago(hours=1).isoformat())
    await seen(client, f.eve, ago(hours=3).isoformat())
    assert (await feed(client, f.eve))["new_entry_ids"] == []


async def test_a_diary_pushed_off_the_page_by_tagged_entries_was_not_looked_at(
    client, db_session, f
):
    """Ten tagged entries fill Mary's first page, so she hasn't seen Sam's diary."""
    others = await make_diary(db_session, f.ana, name="Leo's Diary")
    f.entry.published_at = ago(days=3)
    for i in range(10):
        entry = await published(db_session, others, f"Day {i}", at=ago(days=1))
        await tag(db_session, entry, f.mary, f.ana)
    page = await feed(client, f.mary)
    assert str(f.entry.id) not in [e["id"] for e in page["entries"]]
    await seen(client, f.mary, page["as_of"])
    looked = select(DiaryPermission.last_looked_on).where(DiaryPermission.user_id == f.mary.id)
    assert await db_session.scalar(looked) is None
