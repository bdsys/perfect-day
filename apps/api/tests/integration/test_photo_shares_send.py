"""Sending photos from an entry through a one-person link (tracker row 72)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import select, update

from app.models import Diary, Entry, Photo, PhotoShare, PublicLink, User
from tests.fixtures.factories import make_entry, make_entry_photo, make_photo
from tests.integration.party_helpers import _member, _owner, _set_display_name
from tests.integration.sharing_helpers import register


async def entry_with_photos(db, did: str, n: int = 2) -> tuple[Entry, list[Photo]]:
    """An entry in the diary with *n* of the owner's photos on it."""
    diary = (await db.execute(select(Diary).where(Diary.id == uuid.UUID(did)))).scalar_one()
    owner = await db.get(User, diary.owner_user_id)
    entry = await make_entry(db, diary)
    photos = []
    for i in range(n):
        photo = await make_photo(db, user=owner)
        await make_entry_photo(db, entry=entry, photo=photo, position=i)
        photos.append(photo)
    await db.commit()
    return entry, photos


async def send(client, headers, entry, photos, expect=201) -> dict:
    r = await client.post(
        f"/v1/entries/{entry.id}/photo-shares",
        json={"photo_ids": [str(p.id) for p in photos]},
        headers=headers,
    )
    assert r.status_code == expect, r.text
    return r.json()


async def test_owner_sends_two_photos_and_gets_a_link(client, db_session):
    owner, did = await _owner(client, "share-owner@example.com")
    entry, photos = await entry_with_photos(db_session, did)
    out = await send(client, owner, entry, photos)
    assert out["state"] == "open"
    assert out["photo_count"] == 2
    assert out["url_token"]
    assert out["opened_by_name"] is None
    link = (
        await db_session.execute(
            select(PublicLink).where(PublicLink.target_id == uuid.UUID(out["id"]))
        )
    ).scalar_one()
    assert link.kind == "photo_share"


async def test_editor_on_family_can_send(client, db_session):
    owner, did = await _owner(client, "share-fam@example.com", tier="family")
    editor = await _member(client, owner, did, "share-fam-ed@example.com", role="editor")
    entry, photos = await entry_with_photos(db_session, did)
    await send(client, editor, entry, photos)


async def test_viewer_cannot_send(client, db_session):
    owner, did = await _owner(client, "share-view@example.com")
    viewer = await _member(client, owner, did, "share-view-v@example.com")
    entry, photos = await entry_with_photos(db_session, did)
    r = await client.post(
        f"/v1/entries/{entry.id}/photo-shares",
        json={"photo_ids": [str(photos[0].id)]},
        headers=viewer,
    )
    assert r.status_code == 403


async def test_a_photo_not_on_the_entry_is_refused(client, db_session):
    owner, did = await _owner(client, "share-off@example.com")
    entry, photos = await entry_with_photos(db_session, did, 1)
    _, elsewhere = await entry_with_photos(db_session, did, 1)
    r = await client.post(
        f"/v1/entries/{entry.id}/photo-shares",
        json={"photo_ids": [str(photos[0].id), str(elsewhere[0].id)]},
        headers=owner,
    )
    assert r.status_code == 422
    assert r.json()["error"]["message"] == "photo_not_on_entry"


async def test_twenty_one_photos_are_refused(client, db_session):
    owner, did = await _owner(client, "share-21@example.com")
    entry, photos = await entry_with_photos(db_session, did, 21)
    await send(client, owner, entry, photos, expect=422)


async def test_no_photos_is_refused(client, db_session):
    owner, did = await _owner(client, "share-0@example.com")
    entry, _ = await entry_with_photos(db_session, did, 0)
    await send(client, owner, entry, [], expect=422)


async def test_free_owner_has_three_open_links(client, db_session):
    owner, did = await _owner(client, "share-free@example.com")
    entry, photos = await entry_with_photos(db_session, did, 1)
    made = [await send(client, owner, entry, photos) for _ in range(3)]
    r = await client.post(
        f"/v1/entries/{entry.id}/photo-shares",
        json={"photo_ids": [str(photos[0].id)]},
        headers=owner,
    )
    assert r.status_code == 403
    assert r.json()["detail"]["details"]["source"] == "photo_share"
    assert r.json()["detail"]["details"]["limit"] == 3
    off = await client.delete(f"/v1/photo-shares/{made[0]['id']}", headers=owner)
    assert off.status_code == 204
    await send(client, owner, entry, photos)


async def test_turning_off_hides_the_token(client, db_session):
    owner, did = await _owner(client, "share-turnoff@example.com")
    entry, photos = await entry_with_photos(db_session, did, 1)
    made = await send(client, owner, entry, photos)
    await client.delete(f"/v1/photo-shares/{made['id']}", headers=owner)
    listed = (await client.get(f"/v1/entries/{entry.id}/photo-shares", headers=owner)).json()
    assert [(s["state"], s["url_token"]) for s in listed] == [("off", None)]


async def test_list_shows_opened_by_name(client, db_session):
    owner, did = await _owner(client, "share-opened@example.com")
    entry, photos = await entry_with_photos(db_session, did, 1)
    made = await send(client, owner, entry, photos)
    await register(client, "jane@example.com")
    await _set_display_name("jane@example.com", "Jane Smith")
    jane = (
        await db_session.execute(select(User).where(User.email == "jane@example.com"))
    ).scalar_one()
    await db_session.execute(
        update(PhotoShare)
        .where(PhotoShare.id == uuid.UUID(made["id"]))
        .values(claimed_by_user_id=jane.id, claimed_at=datetime.now(tz=UTC))
    )
    await db_session.commit()
    listed = (await client.get(f"/v1/entries/{entry.id}/photo-shares", headers=owner)).json()
    assert listed[0]["state"] == "opened"
    assert listed[0]["opened_by_name"] == "Jane Smith"
    assert listed[0]["url_token"] is None
