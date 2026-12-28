"""Row 147, release 2: an entry's photos to a friend by name, straight into their photo inbox."""

from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy import delete, func, select, update

from app.core.database import get_session_factory
from app.models import Entry, PhotoShare, PublicLink, ReceivedPhoto, User
from app.services.friends import make_friends, unfriend
from tests.fixtures.factories import make_entry_photo, make_photo, make_user
from tests.integration.talk_helpers import auth, make_family, share
from tests.integration.test_bell import _bell, _new


@pytest.fixture(autouse=True)
def queued(monkeypatch):
    ids: list[uuid.UUID] = []
    monkeypatch.setattr(
        "app.services.photo_shares.queue_shared_photo", lambda rid: ids.append(uuid.UUID(str(rid)))
    )
    return ids


@pytest.fixture
async def f(client, db_session):
    """Sam and Eve are friends; Sam's entry has two photos."""
    family = await make_family(db_session)
    await make_friends(db_session, family.owner.id, family.eve.id)
    family.photos = []
    for i in range(2):
        photo = await make_photo(db_session, user=family.owner)
        await make_entry_photo(db_session, entry=family.entry, photo=photo, position=i)
        family.photos.append(photo)
    await db_session.commit()
    return family


async def send(client, who, f, friend, photos=None):
    body = {"photo_ids": [str(p.id) for p in photos or f.photos], "friend_id": str(friend.id)}
    return await client.post(f"/v1/entries/{f.entry.id}/photo-shares", json=body, headers=auth(who))


def code(r) -> str:
    return r.json()["error"]["message"]


async def test_they_are_in_the_friends_inbox_at_once(client, db_session, f, queued):
    r = await send(client, f.owner, f, f.eve)
    assert r.status_code == 201, r.text
    out = r.json()
    assert (out["state"], out["opened_by_name"], out["photo_count"]) == ("sent", "Eve", 2)
    assert out["url_token"] is None
    assert await db_session.scalar(select(func.count()).select_from(PublicLink)) == 0
    box = (await client.get("/v1/received-photos", headers=auth(f.eve))).json()
    assert [(p["from_name"], p["status"]) for p in box] == [("Sam", "processing")] * 2
    assert len(queued) == 2
    listed = await client.get(f"/v1/entries/{f.entry.id}/photo-shares", headers=auth(f.owner))
    assert [s["state"] for s in listed.json()] == ["sent"]


async def test_the_bell_says_so_and_leads_to_the_inbox(client, db_session, f):
    await send(client, f.owner, f, f.eve)
    (line,) = await _bell(client, f.eve)
    assert (line["kind"], line["names"], line["photos"]) == ("photos", ["Sam"], 2)
    # Nothing about the entry or the diary, which they can't open.
    assert (line["entry_id"], line["entry_title"], line["diary_id"], line["diary_name"]) == (
        None,
        None,
        None,
        None,
    )
    assert await _new(client, f.eve) == 1
    assert await _bell(client, f.owner) == []


async def test_the_owner_hears_when_an_editor_sends_photos(client, db_session, f):
    uma = await make_user(db_session, display_name="Uma")
    await share(db_session, f.diary, uma, role="editor")
    for friend in (f.ana, f.eve):  # Ana is in the diary: no news
        await make_friends(db_session, uma.id, friend.id)
    await db_session.commit()
    for friend in (f.ana, f.eve):
        assert (await send(client, uma, f, friend)).status_code == 201
    (line,) = await _bell(client, f.owner)
    assert (line["kind"], line["names"], line["photos"]) == ("photos_sent", ["Uma", "Eve"], 2)
    assert (line["entry_id"], line["entry_title"]) == (str(f.entry.id), f.entry.title)
    assert await _new(client, f.owner) == 1


async def test_only_to_a_friend_with_a_name(client, db_session, f):
    for stranger in (f.mary, f.owner):
        r = await send(client, f.owner, f, stranger)
        assert (r.status_code, code(r)) == (404, "not_a_friend")
    f.eve.display_name = None
    await db_session.commit()
    r = await send(client, f.owner, f, f.eve)
    assert (r.status_code, code(r)) == (409, "friend_has_no_name")
    assert await db_session.scalar(select(func.count()).select_from(PhotoShare)) == 0


async def test_not_what_is_just_for_us(client, db_session, f):
    f.entry.status = "just_us"
    await db_session.commit()
    r = await send(client, f.owner, f, f.eve)
    assert (r.status_code, code(r)) == (409, "just_us")


async def test_a_full_inbox_sends_nothing_and_says_so(client, db_session, f, monkeypatch, queued):
    monkeypatch.setattr("app.services.photo_shares.BOX_MAX", 1)
    r = await send(client, f.owner, f, f.eve)
    assert (r.status_code, code(r)) == (409, "friend_box_full")
    assert (await _bell(client, f.eve), queued) == ([], [])
    assert await db_session.scalar(select(func.count()).select_from(PhotoShare)) == 0


async def test_no_room_in_the_friends_storage_is_not_the_senders_limit(
    client, db_session, f, monkeypatch
):
    from app.services.tier import tier_limit_error

    async def full(*_a, **_k):
        raise tier_limit_error(source="storage", limit=1, current=1, needed=2)

    monkeypatch.setattr("app.services.photo_shares.ensure_storage_room", full)
    r = await send(client, f.owner, f, f.eve)
    assert (r.status_code, code(r)) == (409, "friend_box_full")


async def test_it_takes_no_place_among_the_open_links(client, db_session, f):
    f.owner.subscription_tier = "free"
    await db_session.commit()
    for _ in range(4):
        assert (await send(client, f.owner, f, f.eve)).status_code == 201
        await db_session.execute(delete(ReceivedPhoto))  # Eve kept none: they are sent again
        await db_session.commit()
    assert await db_session.scalar(select(func.count()).select_from(PhotoShare)) == 4


async def test_a_friend_removed_at_the_same_moment_gets_nothing(client, db_session, f):
    owner, eve, headers = f.owner.id, f.eve.id, auth(f.owner)
    body = {"photo_ids": [str(p.id) for p in f.photos], "friend_id": str(eve)}
    url = f"/v1/entries/{f.entry.id}/photo-shares"
    async with get_session_factory()() as removing:
        await removing.execute(select(User.id).where(User.id == owner))
        assert await unfriend(removing, owner, eve)
        sending = asyncio.create_task(client.post(url, json=body, headers=headers))
        await asyncio.sleep(0.5)
        assert not sending.done()
        await removing.commit()
    r = await sending
    assert (r.status_code, code(r)) == (404, "not_a_friend")
    assert await db_session.scalar(select(func.count()).select_from(ReceivedPhoto)) == 0


async def test_sent_again_they_have_them_once(client, db_session, f):
    """A lost answer, or the other parent: nobody gets a second copy of what is in their inbox."""
    first = (await send(client, f.owner, f, f.eve, f.photos[:1])).json()
    again = await send(client, f.owner, f, f.eve, f.photos[:1])
    assert (again.status_code, again.json()["id"]) == (201, first["id"])
    assert len(await _bell(client, f.eve)) == 1
    both = (await send(client, f.owner, f, f.eve)).json()
    assert both["photo_count"] == 1  # the one that was new
    assert await db_session.scalar(select(func.count()).select_from(ReceivedPhoto)) == 2


async def test_the_owner_hears_also_when_the_entry_or_the_editor_is_gone(client, db_session, f):
    uma = await make_user(db_session, display_name="Uma")
    await share(db_session, f.diary, uma, role="editor")
    await make_friends(db_session, uma.id, f.eve.id)
    await db_session.commit()
    assert (await send(client, uma, f, f.eve)).status_code == 201
    r = await client.delete(f"/v1/entries/{f.entry.id}", headers=auth(uma))
    assert r.status_code == 204
    (line,) = await _bell(client, f.owner)
    assert (line["kind"], line["names"], line["photos"]) == ("photos_sent", ["Uma", "Eve"], 2)
    assert (line["entry_id"], line["entry_title"]) == (None, None)
    assert line["diary_id"] == str(f.diary.id)
    await db_session.execute(update(PhotoShare).values(created_by_user_id=None, entry_id=None))
    await db_session.commit()  # as when both are deleted for good
    (line,) = await _bell(client, f.owner)
    assert line["names"] == ["Someone", "Eve"]
    assert await _new(client, f.owner) == 1


async def test_an_entry_made_just_for_us_at_the_same_moment_is_not_sent(client, db_session, f):
    headers, eve = auth(f.owner), f.eve.id
    body = {"photo_ids": [str(p.id) for p in f.photos], "friend_id": str(eve)}
    url = f"/v1/entries/{f.entry.id}/photo-shares"
    async with get_session_factory()() as other_parent:
        await other_parent.execute(
            update(Entry).where(Entry.id == f.entry.id).values(status="just_us")
        )
        sending = asyncio.create_task(client.post(url, json=body, headers=headers))
        await asyncio.sleep(0.5)
        await other_parent.commit()
    r = await sending
    assert (r.status_code, code(r)) == (409, "just_us")
    assert await db_session.scalar(select(func.count()).select_from(ReceivedPhoto)) == 0


async def test_two_friends_can_send_at_the_same_moment(client, db_session, f):
    """Eve's own send holds her row the way a foreign key does: Sam's doesn't wait for it."""
    async with get_session_factory()() as eves:
        row = select(User.id).where(User.id == f.eve.id)
        await eves.execute(row.with_for_update(read=True, key_share=True))
        r = await asyncio.wait_for(send(client, f.owner, f, f.eve), timeout=5)
    assert r.status_code == 201
