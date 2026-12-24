"""Sending photos from an entry through a one-person link (tracker row 72)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import select, update

from app.models import PhotoShare, PublicLink, User
from tests.integration.party_helpers import _member, _owner, _set_display_name
from tests.integration.photo_share_helpers import entry_with_photos, send
from tests.integration.sharing_helpers import register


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
    await _set_display_name("share-fam-ed@example.com", "Alex")
    entry, photos = await entry_with_photos(db_session, did)
    await send(client, editor, entry, photos)


async def test_an_editor_without_a_name_is_asked_for_one(client, db_session):
    """The link names who sent it; an editor's link must not name the owner instead."""
    owner, did = await _owner(client, "share-noname@example.com", tier="family")
    editor = await _member(client, owner, did, "share-noname-ed@example.com", role="editor")
    entry, photos = await entry_with_photos(db_session, did)
    r = await client.post(
        f"/v1/entries/{entry.id}/photo-shares",
        json={"photo_ids": [str(photos[0].id)]},
        headers=editor,
    )
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "display_name_required"
    assert r.json()["detail"]["details"] == {"caller_is_owner": True}


async def test_a_deleted_entrys_link_frees_its_slot(client, db_session):
    from app.models import Entry

    owner, did = await _owner(client, "share-slot@example.com")
    entry, photos = await entry_with_photos(db_session, did, 1)
    for _ in range(3):
        await send(client, owner, entry, photos)
    entry_id = entry.id
    await db_session.execute(
        update(Entry).where(Entry.id == entry_id).values(deleted_at=datetime.now(tz=UTC))
    )
    await db_session.commit()
    other, more = await entry_with_photos(db_session, did, 1)
    await send(client, owner, other, more)


async def test_viewer_cannot_send(client, db_session):
    owner, did = await _owner(client, "share-view@example.com")
    viewer = await _member(client, owner, did, "share-view-v@example.com")
    entry, photos = await entry_with_photos(db_session, did)

    async def try_to_send() -> int:
        r = await client.post(
            f"/v1/entries/{entry.id}/photo-shares",
            json={"photo_ids": [str(photos[0].id)]},
            headers=viewer,
        )
        return r.status_code

    assert await try_to_send() == 404  # a draft: they aren't told it is there
    entry.status = "published"
    await db_session.commit()
    assert await try_to_send() == 403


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
