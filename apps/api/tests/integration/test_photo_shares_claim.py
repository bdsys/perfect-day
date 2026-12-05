"""The sign-in-first link page and the one-person claim (tracker row 72)."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, select, update

from app.models import DiaryPermission, Entry, EntryPhoto, Photo, PhotoShare, ReceivedPhoto, User
from tests.integration.party_helpers import _member, _owner, _set_display_name
from tests.integration.photo_share_helpers import entry_with_photos, send
from tests.integration.sharing_helpers import register, set_tier


@pytest.fixture(autouse=True)
def queued(monkeypatch):
    """Claims queue the copy job; record the ids instead."""
    ids: list[uuid.UUID] = []
    monkeypatch.setattr(
        "app.services.photo_shares.queue_shared_photo", lambda rid: ids.append(uuid.UUID(str(rid)))
    )
    return ids


async def _shared(client, db, email="claim-owner@example.com", n=2, tier="free"):
    owner, did = await _owner(client, email, tier=tier, name="Sam")
    entry, photos = await entry_with_photos(db, did, n)
    out = await send(client, owner, entry, photos)
    return owner, did, entry, photos, out


async def _claim(client, headers, token):
    return await client.post("/v1/photo-shares/claim", json={"token": token}, headers=headers)


async def _rows(db, email):
    user = (await db.execute(select(User).where(User.email == email))).scalar_one()
    return (
        (await db.execute(select(ReceivedPhoto).where(ReceivedPhoto.user_id == user.id)))
        .scalars()
        .all()
    )


def _message(r) -> str:
    return r.json()["error"]["message"]


async def test_signed_out_page_shows_name_count_and_nothing_else(client, db_session):
    *_, out = await _shared(client, db_session)
    r = await client.get(f"/v1/public/{out['url_token']}")
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == {"kind", "photo_share"}
    assert body["kind"] == "photo_share"
    assert body["photo_share"] == {"shared_by": "Sam", "photo_count": 2, "state": "open"}


async def test_first_account_gets_the_photos(client, db_session, queued):
    *_, out = await _shared(client, db_session)
    jane = await register(client, "claim-jane@example.com")
    r = await _claim(client, jane, out["url_token"])
    assert r.status_code == 200, r.text
    assert r.json() == {"received": 2, "of": 2}
    rows = await _rows(db_session, "claim-jane@example.com")
    assert [(row.status, row.from_name) for row in rows] == [("processing", "Sam")] * 2
    assert sorted(queued) == sorted(row.id for row in rows)


async def test_a_second_account_sees_already_opened(client, db_session):
    *_, out = await _shared(client, db_session)
    jane = await register(client, "claim-first@example.com")
    assert (await _claim(client, jane, out["url_token"])).status_code == 200
    kim = await register(client, "claim-second@example.com")
    r = await _claim(client, kim, out["url_token"])
    assert (r.status_code, _message(r)) == (409, "already_opened")
    page = await client.get(f"/v1/public/{out['url_token']}")
    # Once opened, a forwarded link tells nobody who sent what.
    assert page.json()["photo_share"] == {"shared_by": None, "photo_count": 0, "state": "opened"}
    assert await _rows(db_session, "claim-second@example.com") == []


async def test_the_claimer_opening_it_again_is_sent_to_their_photos(client, db_session):
    *_, out = await _shared(client, db_session)
    jane = await register(client, "claim-again@example.com")
    assert (await _claim(client, jane, out["url_token"])).status_code == 200
    r = await _claim(client, jane, out["url_token"])
    assert (r.status_code, _message(r)) == (409, "already_yours")
    assert len(await _rows(db_session, "claim-again@example.com")) == 2


async def test_two_claims_at_once_give_the_photos_to_one(client, db_session):
    *_, out = await _shared(client, db_session)
    a = await register(client, "claim-race-a@example.com")
    b = await register(client, "claim-race-b@example.com")
    ra, rb = await asyncio.gather(
        _claim(client, a, out["url_token"]), _claim(client, b, out["url_token"])
    )
    assert sorted([ra.status_code, rb.status_code]) == [200, 409]
    got = [
        len(await _rows(db_session, "claim-race-a@example.com")),
        len(await _rows(db_session, "claim-race-b@example.com")),
    ]
    assert sorted(got) == [0, 2]


async def test_the_sender_cannot_claim_their_own_link(client, db_session):
    owner, *_, out = await _shared(client, db_session)
    r = await _claim(client, owner, out["url_token"])
    assert (r.status_code, _message(r)) == (409, "own_link")
    jane = await register(client, "claim-after-own@example.com")
    assert (await _claim(client, jane, out["url_token"])).status_code == 200


async def test_a_photo_taken_off_the_entry_is_not_sent(client, db_session, queued):
    _, _, entry, photos, out = await _shared(client, db_session)
    await db_session.execute(
        delete(EntryPhoto).where(
            EntryPhoto.entry_id == entry.id, EntryPhoto.photo_id == photos[0].id
        )
    )
    await db_session.commit()
    jane = await register(client, "claim-off@example.com")
    r = await _claim(client, jane, out["url_token"])
    assert r.json() == {"received": 1, "of": 2}
    rows = await _rows(db_session, "claim-off@example.com")
    assert [row.source_photo_id for row in rows] == [photos[1].id]


async def test_a_deleted_photo_is_not_sent(client, db_session):
    _, _, _, photos, out = await _shared(client, db_session)
    await db_session.execute(
        update(Photo).where(Photo.id == photos[1].id).values(deleted_at=datetime.now(tz=UTC))
    )
    await db_session.commit()
    jane = await register(client, "claim-deleted@example.com")
    r = await _claim(client, jane, out["url_token"])
    assert r.json() == {"received": 1, "of": 2}


async def test_none_left_claims_nothing(client, db_session, queued):
    _, _, entry, _, out = await _shared(client, db_session)
    await db_session.execute(delete(EntryPhoto).where(EntryPhoto.entry_id == entry.id))
    await db_session.commit()
    jane = await register(client, "claim-none@example.com")
    r = await _claim(client, jane, out["url_token"])
    assert (r.status_code, _message(r)) == (409, "nothing_left")
    share = await db_session.get(PhotoShare, uuid.UUID(out["id"]))
    await db_session.refresh(share)
    assert share.claimed_at is None
    assert queued == []


async def _dead(client, token, email):
    page = await client.get(f"/v1/public/{token}")
    assert page.status_code == 404, page.text
    who = await register(client, email)
    r = await _claim(client, who, token)
    assert r.status_code == 404, r.text


async def test_a_deleted_entry_kills_the_link(client, db_session):
    owner, _, entry, _, out = await _shared(client, db_session)
    await db_session.execute(
        update(Entry).where(Entry.id == entry.id).values(deleted_at=datetime.now(tz=UTC))
    )
    await db_session.commit()
    await _dead(client, out["url_token"], "claim-entry-gone@example.com")


async def test_an_expired_link_is_dead(client, db_session):
    *_, out = await _shared(client, db_session)
    await db_session.execute(
        update(PhotoShare)
        .where(PhotoShare.id == uuid.UUID(out["id"]))
        .values(expires_at=datetime.now(tz=UTC) - timedelta(minutes=1))
    )
    await db_session.commit()
    await _dead(client, out["url_token"], "claim-expired@example.com")


async def test_a_turned_off_link_is_dead(client, db_session):
    owner, *_, out = await _shared(client, db_session)
    await client.delete(f"/v1/photo-shares/{out['id']}", headers=owner)
    await _dead(client, out["url_token"], "claim-off-link@example.com")


async def _editor_share(client, db, email):
    owner, did = await _owner(client, email, tier="family", name="Sam")
    editor = await _member(client, owner, did, f"ed-{email}", role="editor")
    await _set_display_name(f"ed-{email}", "Alex")
    entry, photos = await entry_with_photos(db, did, 1)
    out = await send(client, editor, entry, photos)
    return did, out


async def test_an_editors_link_names_the_editor(client, db_session):
    _, out = await _editor_share(client, db_session, "claim-ed-name@example.com")
    page = await client.get(f"/v1/public/{out['url_token']}")
    assert page.json()["photo_share"]["shared_by"] == "Alex"


async def test_a_removed_editors_link_is_dead(client, db_session):
    did, out = await _editor_share(client, db_session, "claim-ed-gone@example.com")
    editor = (
        await db_session.execute(select(User).where(User.email == "ed-claim-ed-gone@example.com"))
    ).scalar_one()
    await db_session.execute(
        delete(DiaryPermission).where(
            DiaryPermission.diary_id == uuid.UUID(did), DiaryPermission.user_id == editor.id
        )
    )
    await db_session.commit()
    await _dead(client, out["url_token"], "claim-ed-gone-x@example.com")


async def test_an_editors_link_dies_when_the_owner_leaves_family(client, db_session):
    _, out = await _editor_share(client, db_session, "claim-ed-plan@example.com")
    await set_tier("claim-ed-plan@example.com", "plus")
    await _dead(client, out["url_token"], "claim-ed-plan-x@example.com")


async def test_a_blocked_sender_kills_the_link(client, db_session):
    _, out = await _editor_share(client, db_session, "claim-ed-blocked@example.com")
    await db_session.execute(
        update(User)
        .where(User.email == "ed-claim-ed-blocked@example.com")
        .values(deleted_at=datetime.now(tz=UTC))
    )
    await db_session.commit()
    await _dead(client, out["url_token"], "claim-ed-blocked-x@example.com")


async def test_a_full_box_refuses_and_leaves_the_link_open(client, db_session):
    *_, out = await _shared(client, db_session)
    jane_headers = await register(client, "claim-full@example.com")
    jane = (
        await db_session.execute(select(User).where(User.email == "claim-full@example.com"))
    ).scalar_one()
    db_session.add_all(
        ReceivedPhoto(user_id=jane.id, from_name="X", status="ready") for _ in range(499)
    )
    await db_session.commit()
    r = await _claim(client, jane_headers, out["url_token"])
    assert (r.status_code, _message(r)) == (409, "box_full")
    share = await db_session.get(PhotoShare, uuid.UUID(out["id"]))
    await db_session.refresh(share)
    assert share.claimed_at is None
    ten = (
        (
            await db_session.execute(
                select(ReceivedPhoto.id).where(ReceivedPhoto.user_id == jane.id).limit(10)
            )
        )
        .scalars()
        .all()
    )
    await db_session.execute(delete(ReceivedPhoto).where(ReceivedPhoto.id.in_(ten)))
    await db_session.commit()
    assert (await _claim(client, jane_headers, out["url_token"])).status_code == 200


async def test_failed_rows_do_not_count_towards_the_box(client, db_session):
    *_, out = await _shared(client, db_session)
    headers = await register(client, "claim-failed@example.com")
    user = (
        await db_session.execute(select(User).where(User.email == "claim-failed@example.com"))
    ).scalar_one()
    db_session.add_all(
        ReceivedPhoto(user_id=user.id, from_name="X", status="failed") for _ in range(500)
    )
    await db_session.commit()
    assert (await _claim(client, headers, out["url_token"])).status_code == 200


async def test_signed_out_claim_is_refused(client, db_session):
    *_, out = await _shared(client, db_session)
    r = await client.post("/v1/photo-shares/claim", json={"token": out["url_token"]})
    assert r.status_code == 401
