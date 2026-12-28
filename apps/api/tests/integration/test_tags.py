"""Tagging friends in entries (row 148): who may tag, the limits, and everything that ends a tag."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import select

from app.models import DiaryPermission, Entry, EntryTag, TakenBackRecord, User
from app.services import friends
from app.services.tags import MAX_TAGS
from tests.fixtures.factories import make_diary, make_entry, make_user
from tests.integration.talk_helpers import auth, make_family, published, share

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def f(client, db_session):
    """Sam's diary with Mary and Ana in it, and an entry. Eve is Sam's friend and not in it."""
    family = await make_family(db_session)
    for who in (family.eve, family.mary):
        await friends.make_friends(db_session, family.owner.id, who.id)
    await db_session.commit()
    return family


async def tag(client, by, entry, who):
    body = {"user_id": str(who.id)}
    return await client.post(f"/v1/entries/{entry.id}/tags", json=body, headers=auth(by))


async def untag(client, by, entry, who):
    body = {"user_id": str(who.id)}
    return await client.post(f"/v1/entries/{entry.id}/tags/remove", json=body, headers=auth(by))


async def tagged(db, entry) -> set:
    db.expire_all()
    found = await db.scalars(select(EntryTag.user_id).where(EntryTag.entry_id == entry))
    return set(found)


def code(r) -> str:
    body = r.json()
    return body["detail"]["code"] if "detail" in body else body["error"]["message"]


# --- tagging ------------------------------------------------------------------------------


async def test_a_friend_is_tagged_once_and_everyone_who_reads_it_sees_who(client, f):
    r = await tag(client, f.owner, f.entry, f.eve)
    assert r.status_code == 200, r.text
    assert [p["name"] for p in r.json()] == ["Eve"]
    assert (await tag(client, f.owner, f.entry, f.eve)).json() == r.json()
    for reader in (f.owner, f.mary):
        entry = (await client.get(f"/v1/entries/{f.entry.id}", headers=auth(reader))).json()
        assert [p["name"] for p in entry["tags"]] == ["Eve"]
        assert "@" not in str(entry["tags"])  # a person here is a name and a picture


async def test_the_friends_to_pick_from_the_lately_tagged_first(client, db_session, f):
    nameless = await make_user(db_session, display_name=None)
    await friends.make_friends(db_session, f.owner.id, nameless.id)
    await db_session.commit()
    url = f"/v1/entries/{f.entry.id}/taggable"

    async def names():
        return [p["name"] for p in (await client.get(url, headers=auth(f.owner))).json()]

    assert await names() == ["Eve", "Mary"]
    await tag(client, f.owner, f.entry, f.mary)
    assert await names() == ["Mary", "Eve"]
    assert (await client.get(url, headers=auth(f.mary))).status_code == 403
    assert (await client.get(url, headers=auth(f.eve))).status_code == 404


async def test_a_friend_removed_at_the_same_moment_is_not_left_tagged(client, db_session, f):
    """The tag is on its way, not saved yet, when the friend is removed: removing waits for
    it, and takes it off."""
    from app.core.database import get_session_factory
    from app.services.tags import add_tags

    entry_id, eve = f.entry.id, f.eve.id
    async with get_session_factory()() as tagging:
        entry, sam = await tagging.get(Entry, entry_id), await tagging.get(User, f.owner.id)
        await add_tags(tagging, entry, sam, [eve])
        body = {"user_id": str(eve)}
        removing = asyncio.create_task(
            client.post("/v1/friends/remove", json=body, headers=auth(f.owner))
        )
        await asyncio.sleep(0.5)
        assert not removing.done()
        await tagging.commit()
    assert (await removing).status_code == 204
    assert await tagged(db_session, entry_id) == set()


async def test_more_than_ten_in_one_save_says_so(client, db_session, f):
    many = [str(uuid.uuid4()) for _ in range(MAX_TAGS + 1)]
    r = await client.patch(
        f"/v1/entries/{f.entry.id}", json={"add_tags": many}, headers=auth(f.owner)
    )
    assert (r.status_code, code(r)) == (409, "too_many_tags")


async def test_a_tag_made_since_the_draft_was_read_stops_the_publishing(client, db_session, f):
    """A parent never publishes to somebody they weren't shown."""
    draft = await make_entry(db_session, f.diary, title="Later", status="draft")
    await db_session.commit()
    url = f"/v1/entries/{draft.id}"
    read = (await client.get(url, headers=auth(f.owner))).json()["review_version"]
    await tag(client, f.owner, draft, f.eve)
    r = await client.post(f"{url}/publish", json={"version": read}, headers=auth(f.owner))
    assert (r.status_code, code(r)) == (409, "draft_changed")
    # What a save with a pick answers is the version to publish.
    body = {"add_tags": [str(f.mary.id)]}
    saved = (await client.patch(url, json=body, headers=auth(f.owner))).json()["review_version"]
    assert saved == (await client.get(url, headers=auth(f.owner))).json()["review_version"]
    r = await client.post(f"{url}/publish", json={"version": saved}, headers=auth(f.owner))
    assert r.status_code == 200, r.text


async def test_who_may_tag_and_whom(client, db_session, f):
    editor = await make_user(db_session, display_name="Uma")
    await share(db_session, f.diary, editor, role="editor")
    nameless = await make_user(db_session, display_name=" ")
    await friends.make_friends(db_session, f.owner.id, nameless.id)
    await db_session.commit()
    ana, eve = f.ana, f.eve
    r = await tag(client, f.owner, f.entry, ana)  # no friend of Sam's
    assert (r.status_code, code(r)) == (404, "not_a_friend")
    assert (await tag(client, editor, f.entry, eve)).status_code == 404  # Sam's friend, not hers
    assert (await tag(client, f.mary, f.entry, eve)).status_code == 403  # a viewer
    assert (await tag(client, eve, f.entry, f.owner)).status_code == 404  # not in the diary
    r = await tag(client, f.owner, f.entry, nameless)
    assert (r.status_code, code(r)) == (409, "friend_has_no_name")
    await friends.make_friends(db_session, editor.id, eve.id)
    await db_session.commit()
    assert (await tag(client, editor, f.entry, eve)).status_code == 200


async def test_at_most_ten_also_at_the_same_moment(client, db_session, f):
    people = [await make_user(db_session, display_name=f"P{i}") for i in range(MAX_TAGS + 1)]
    for p in people:
        await friends.make_friends(db_session, f.owner.id, p.id)
    await db_session.commit()
    for p in people[: MAX_TAGS - 1]:
        assert (await tag(client, f.owner, f.entry, p)).status_code == 200
    last = await asyncio.gather(*(tag(client, f.owner, f.entry, p) for p in people[-2:]))
    assert sorted(r.status_code for r in last) == [200, 409]
    assert code(next(r for r in last if r.status_code == 409)) == "too_many_tags"
    assert len(await tagged(db_session, f.entry.id)) == MAX_TAGS


async def test_a_pick_in_the_text_is_saved_with_it_or_not_at_all(client, db_session, f):
    url, entry_id = f"/v1/entries/{f.entry.id}", f.entry.id
    eve, ana, sam = f.eve.id, str(f.ana.id), auth(f.owner)
    body = {"body_markdown": "A castle with Eve", "add_tags": [str(eve)]}
    assert (await client.patch(url, json=body, headers=sam)).status_code == 200
    assert await tagged(db_session, entry_id) == {eve}
    refused = {"body_markdown": "And Ana", "add_tags": [ana]}
    assert (await client.patch(url, json=refused, headers=sam)).status_code == 404
    got = (await client.get(url, headers=sam)).json()
    assert got["body_markdown"] == "A castle with Eve"
    # Taking the name out of the text closes nothing.
    gone = {"body_markdown": "A castle"}
    assert (await client.patch(url, json=gone, headers=sam)).status_code == 200
    assert len(await tagged(db_session, entry_id)) == 1


# --- what ends one ------------------------------------------------------------------------


async def test_who_may_take_a_tag_off(client, db_session, f):
    await tag(client, f.owner, f.entry, f.eve)
    assert (await untag(client, f.mary, f.entry, f.eve)).status_code == 403
    assert (await untag(client, f.ana, f.entry, f.ana)).status_code == 404  # she has none
    assert (await untag(client, f.eve, f.entry, f.eve)).status_code == 204
    assert (await untag(client, f.eve, f.entry, f.eve)).status_code == 404
    await tag(client, f.owner, f.entry, f.eve)
    assert (await untag(client, f.owner, f.entry, f.eve)).status_code == 204
    state = await db_session.scalar(
        select(TakenBackRecord.state)
        .where(TakenBackRecord.subject == "entry_tag")
        .order_by(TakenBackRecord.seq.desc())
        .limit(1)
    )
    assert state == "gone"


async def _everywhere(client, db, f):
    """Eve is tagged in Sam's entry by Sam and in another by Uma, who edits Sam's diary; and by
    Sam in an entry of Uma's own diary, where Uma has tagged her too, in a second one."""
    uma = await make_user(db, display_name="Uma", subscription_tier="family")
    await share(db, f.diary, uma, role="editor")
    hers = await make_diary(db, uma, name="Leo's Diary")
    await share(db, hers, f.owner, role="editor")
    await friends.make_friends(db, uma.id, f.eve.id)
    await db.commit()
    by_uma = await published(db, f.diary, "Zoo")
    at_umas, umas_own = await published(db, hers, "Park"), await published(db, hers, "Pool")
    for who, entry in (
        (f.owner, f.entry), (uma, by_uma), (f.owner, at_umas), (uma, umas_own),
    ):  # fmt: skip
        assert (await tag(client, who, entry, f.eve)).status_code == 200
    return [e.id for e in (f.entry, by_uma, at_umas, umas_own)]


async def test_removing_a_friend_ends_what_you_opened_and_what_is_in_your_diary(
    client, db_session, f
):
    entries = await _everywhere(client, db_session, f)
    body = {"user_id": str(f.eve.id)}
    r = await client.post("/v1/friends/remove", json=body, headers=auth(f.owner))
    assert r.status_code == 204
    assert [bool(await tagged(db_session, e)) for e in entries] == [False, False, False, True]


async def test_keeping_what_you_shared_keeps_the_tags(client, db_session, f):
    entries = await _everywhere(client, db_session, f)
    body = {"user_id": str(f.eve.id), "keep_access": True}
    r = await client.post("/v1/friends/remove", json=body, headers=auth(f.owner))
    assert r.status_code == 204
    assert all([await tagged(db_session, e) for e in entries])


async def test_the_friend_who_removes_you_keeps_your_entry(client, db_session, f):
    await tag(client, f.owner, f.entry, f.eve)
    entry_id, body = f.entry.id, {"user_id": str(f.owner.id)}
    r = await client.post("/v1/friends/remove", json=body, headers=auth(f.eve))
    assert r.status_code == 204
    assert await tagged(db_session, entry_id)


@pytest.mark.parametrize("by_the_owner", [True, False])
async def test_out_of_the_diary_is_out_of_its_entries(client, db_session, f, by_the_owner):
    await tag(client, f.owner, f.entry, f.mary)
    await tag(client, f.owner, f.entry, f.eve)
    entry_id, eve = f.entry.id, f.eve.id
    who = f.owner if by_the_owner else f.mary
    url = f"/v1/diaries/{f.diary.id}/permissions/{f.mary.id}"
    assert (await client.delete(url, headers=auth(who))).status_code == 204
    assert await tagged(db_session, entry_id) == {eve}


async def test_a_diary_that_changes_hands_keeps_its_tags(client, db_session, f):
    from app.workers.handover import give_diary

    await tag(client, f.owner, f.entry, f.eve)
    entry_id, mary = f.entry.id, f.mary.id
    await give_diary(db_session, f.diary, mary)
    await db_session.commit()
    assert await tagged(db_session, entry_id)
    hers = select(DiaryPermission.id).where(DiaryPermission.user_id == mary)
    assert await db_session.scalar(hers) is None


async def test_a_draft_can_be_tagged(client, db_session, f):
    draft = await make_entry(db_session, f.diary, title="Later", status="draft")
    await db_session.commit()
    assert (await tag(client, f.owner, draft, f.eve)).status_code == 200
    draft.deleted_at = datetime.now(UTC)
    await db_session.commit()
    assert (await tag(client, f.owner, draft, f.mary)).status_code == 404


async def test_the_draft_list_says_which_tagged_friends_will_see_each(client, db_session, f):
    """Eve isn't in the diary, so she is named; Mary is, and counts already."""
    tagged_draft = await make_entry(db_session, f.diary, title="Later", status="draft")
    await make_entry(db_session, f.diary, title="Other", status="draft")
    await db_session.commit()
    for who in (f.eve, f.mary):
        assert (await tag(client, f.owner, tagged_draft, who)).status_code == 200
    r = await client.get(f"/v1/diaries/{f.diary.id}/drafts", headers=auth(f.owner))
    assert {e["title"]: e["guests"] for e in r.json()["entries"]} == {"Later": ["Eve"], "Other": []}
    one = (await client.get(f"/v1/entries/{tagged_draft.id}", headers=auth(f.owner))).json()
    assert one["guests"] == ["Eve"]


async def test_your_friends_say_how_many_entries_removing_them_closes(client, db_session, f):
    await _everywhere(client, db_session, f)
    friends_ = (await client.get("/v1/friends", headers=auth(f.owner))).json()["friends"]
    # Three of the four: Uma's own, in her own diary, stays open.
    assert {p["name"]: p["tagged_entries"] for p in friends_} == {"Eve": 3, "Mary": 0}


async def test_and_not_the_ones_that_are_closed_already_or_stay_open(client, db_session, f):
    draft = await make_entry(db_session, f.diary, title="Later", status="draft")
    hers = await make_diary(db_session, f.ana, name="Leo's Diary")
    await share(db_session, hers, f.owner, role="editor")
    await share(db_session, hers, f.eve)
    f.ana.subscription_tier = "family"
    await db_session.commit()
    in_hers = await published(db_session, hers, "Park")
    for entry in (draft, in_hers):  # one she can't open, one she reads in Ana's diary
        assert (await tag(client, f.owner, entry, f.eve)).status_code == 200
    friends_ = (await client.get("/v1/friends", headers=auth(f.owner))).json()["friends"]
    assert {p["name"]: p["tagged_entries"] for p in friends_} == {"Eve": 0, "Mary": 0}
