"""Row 147, release 2: an entry's photos to a friend by name, straight into their photo inbox."""

from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy import func, select

from app.models import PhotoShare, PublicLink, ReceivedPhoto, User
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


async def send(client, who, f, friend):
    body = {"photo_ids": [str(p.id) for p in f.photos], "friend_id": str(friend.id)}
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


async def test_a_friend_removed_at_the_same_moment_gets_nothing(client, db_session, f):
    from app.core.database import get_session_factory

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
