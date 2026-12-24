"""The Shared-with-you box: list, delete, and add a photo to a diary (tracker row 72)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update

from app.models import Diary, EntryPhoto, Photo, ReceivedPhoto, User
from tests.fixtures.factories import make_entry
from tests.integration.party_helpers import _owner
from tests.integration.photo_share_helpers import copy_now, received_photo
from tests.integration.sharing_helpers import register


@pytest.fixture(autouse=True)
def queued(monkeypatch):
    ids: list[uuid.UUID] = []
    monkeypatch.setattr(
        "app.services.photo_shares.queue_shared_photo", lambda rid: ids.append(uuid.UUID(str(rid)))
    )
    return ids


class _Ids:
    def __init__(self, id: uuid.UUID, photo_id: uuid.UUID | None) -> None:
        self.id, self.photo_id = id, photo_id


async def _ready(client, db, email):
    """A ready received photo: plain ids, safe to use after the session is expired."""
    row, headers, _ = await received_photo(client, db, email)
    rid = row.id
    await copy_now(rid)
    db.expire_all()
    fresh = await db.get(ReceivedPhoto, rid)
    return _Ids(fresh.id, fresh.photo_id), headers


async def _user(db, email) -> User:
    return (await db.execute(select(User).where(User.email == email))).scalar_one()


async def test_list_shows_only_my_photos(client, db_session):
    mine, headers = await _ready(client, db_session, "box-mine@example.com")
    await _ready(client, db_session, "box-theirs@example.com")
    r = await client.get("/v1/received-photos", headers=headers)
    assert r.status_code == 200
    body = r.json()
    assert [item["id"] for item in body] == [str(mine.id)]
    assert body[0]["status"] == "ready"
    assert body[0]["from_name"] == "Sam"
    assert body[0]["photo_id"] == str(mine.photo_id)


async def test_received_photos_are_not_in_the_library(client, db_session):
    _, headers = await _ready(client, db_session, "box-library@example.com")
    r = await client.get("/v1/photos", headers=headers)
    assert r.json() == []


def _keys_under(s3_client, bucket, prefix) -> list[str]:
    resp = s3_client.list_objects_v2(Bucket=bucket, Prefix=prefix)
    return sorted(o["Key"] for o in resp.get("Contents", []))


async def test_delete_removes_my_copy(client, db_session, s3_client, photos_bucket):
    row, headers = await _ready(client, db_session, "box-delete@example.com")
    me = await _user(db_session, "box-delete@example.com")
    prefix = f"{me.id}/{row.photo_id}"
    assert _keys_under(s3_client, photos_bucket, prefix)
    r = await client.delete(f"/v1/received-photos/{row.id}", headers=headers)
    assert r.status_code == 204
    db_session.expire_all()
    assert await db_session.get(ReceivedPhoto, row.id) is None
    # Gone for good: the row and every stored object, as the confirm promises.
    assert await db_session.get(Photo, row.photo_id) is None
    assert _keys_under(s3_client, photos_bucket, prefix) == []
    assert (await client.get(f"/v1/photos/{row.photo_id}", headers=headers)).status_code == 404


async def test_a_box_photo_cannot_be_attached_directly(client, db_session):
    row, headers = await _ready(client, db_session, "box-direct@example.com")
    r = await client.post("/v1/diaries", json={"name": "Mine", "timezone": "UTC"}, headers=headers)
    diary = await db_session.get(Diary, uuid.UUID(r.json()["id"]))
    entry_id = (await make_entry(db_session, diary)).id
    r = await client.post(
        f"/v1/entries/{entry_id}/photos", json={"photo_id": str(row.photo_id)}, headers=headers
    )
    assert r.status_code == 404


async def test_someone_else_cannot_delete_mine(client, db_session):
    row, _ = await _ready(client, db_session, "box-other-del@example.com")
    other = await register(client, "box-other-del-x@example.com")
    r = await client.delete(f"/v1/received-photos/{row.id}", headers=other)
    assert r.status_code == 404


async def _my_diary(client, db, email, tier="free"):
    headers, did = await _owner(client, email, tier=tier, name="Jane")
    diary = (await db.execute(select(Diary).where(Diary.id == uuid.UUID(did)))).scalar_one()
    return headers, diary


async def test_add_to_my_entry_attaches_my_photo(client, db_session):
    row, headers = await _ready(client, db_session, "box-add@example.com")
    # The recipient's own diary, made after the claim.
    r = await client.post("/v1/diaries", json={"name": "Mine", "timezone": "UTC"}, headers=headers)
    did = uuid.UUID(r.json()["id"])
    diary = await db_session.get(Diary, did)
    entry_id = (await make_entry(db_session, diary)).id
    r = await client.post(
        f"/v1/received-photos/{row.id}/add",
        json={"diary_id": str(did), "entry_id": str(entry_id)},
        headers=headers,
    )
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["entry_id"] == str(entry_id)
    db_session.expire_all()
    assert await db_session.get(ReceivedPhoto, row.id) is None
    attached = (
        (await db_session.execute(select(EntryPhoto).where(EntryPhoto.entry_id == entry_id)))
        .scalars()
        .all()
    )
    assert [str(ep.photo_id) for ep in attached] == [out["photo_id"]]
    me = await _user(db_session, "box-add@example.com")
    assert (await db_session.get(Photo, uuid.UUID(out["photo_id"]))).user_id == me.id


async def test_add_to_a_diary_i_edit_makes_the_owners_copy(client, db_session):
    row, headers = await _ready(client, db_session, "box-editor@example.com")
    owner_headers, did = await _owner(
        client, "box-editor-owner@example.com", tier="family", name="Kim"
    )
    # The recipient joins Kim's diary as an editor through the usual invitation.
    from tests.integration.sharing_helpers import accept, invite

    created = await invite(client, owner_headers, did, "box-editor@example.com", "editor")
    assert (await accept(client, headers, created["token"])).status_code == 200
    diary = (await db_session.execute(select(Diary).where(Diary.id == uuid.UUID(did)))).scalar_one()
    entry_id = (await make_entry(db_session, diary)).id
    r = await client.post(
        f"/v1/received-photos/{row.id}/add",
        json={"diary_id": did, "entry_id": str(entry_id)},
        headers=headers,
    )
    assert r.status_code == 201, r.text
    owner_id = (await _user(db_session, "box-editor-owner@example.com")).id
    db_session.expire_all()
    copy = await db_session.get(Photo, uuid.UUID(r.json()["photo_id"]))
    assert copy.user_id == owner_id
    # It is the owner's photo, but the editor put it there: not news to them.
    link = await db_session.get(EntryPhoto, (entry_id, copy.id))
    assert link.added_by_user_id == (await _user(db_session, "box-editor@example.com")).id
    assert link.added_at is not None
    assert await db_session.get(Photo, row.photo_id) is None
    assert await db_session.get(ReceivedPhoto, row.id) is None


async def test_add_to_a_new_entry_for_a_day(client, db_session):
    row, headers = await _ready(client, db_session, "box-newday@example.com")
    r = await client.post("/v1/diaries", json={"name": "Mine", "timezone": "UTC"}, headers=headers)
    did = r.json()["id"]
    r = await client.post(
        f"/v1/received-photos/{row.id}/add",
        json={"diary_id": did, "entry_date": "2026-03-14"},
        headers=headers,
    )
    assert r.status_code == 201, r.text
    entry = (await client.get(f"/v1/entries/{r.json()['entry_id']}", headers=headers)).json()
    assert entry["entry_date"] == "2026-03-14"


async def test_add_respects_photos_per_entry_on_free(client, db_session):
    from app.services.tier import PLAN_LIMITS

    row, headers = await _ready(client, db_session, "box-full-entry@example.com")
    r = await client.post("/v1/diaries", json={"name": "Mine", "timezone": "UTC"}, headers=headers)
    did = uuid.UUID(r.json()["id"])
    diary = await db_session.get(Diary, did)
    entry = await make_entry(db_session, diary)
    me = await _user(db_session, "box-full-entry@example.com")
    from tests.fixtures.factories import make_entry_photo, make_photo

    for i in range(PLAN_LIMITS["free"].photos_per_entry):
        await make_entry_photo(
            db_session, entry=entry, photo=await make_photo(db_session, user=me), position=i
        )
    await db_session.commit()
    r = await client.post(
        f"/v1/received-photos/{row.id}/add",
        json={"diary_id": str(did), "entry_id": str(entry.id)},
        headers=headers,
    )
    assert r.status_code == 403
    assert r.json()["detail"]["details"]["source"] == "photo"
    db_session.expire_all()
    assert (await db_session.get(ReceivedPhoto, row.id)).status == "ready"


async def test_a_viewer_cannot_add(client, db_session):
    row, headers = await _ready(client, db_session, "box-viewer@example.com")
    owner_headers, did = await _owner(client, "box-viewer-owner@example.com", name="Kim")
    from tests.integration.sharing_helpers import accept, invite

    created = await invite(client, owner_headers, did, "box-viewer@example.com", "viewer")
    assert (await accept(client, headers, created["token"])).status_code == 200
    r = await client.post(
        f"/v1/received-photos/{row.id}/add",
        json={"diary_id": did, "entry_date": "2026-03-14"},
        headers=headers,
    )
    assert r.status_code == 403


async def test_a_photo_still_being_made_cannot_be_added(client, db_session):
    row, headers, _ = await received_photo(client, db_session, "box-processing@example.com")
    row = _Ids(row.id, None)
    r = await client.post("/v1/diaries", json={"name": "Mine", "timezone": "UTC"}, headers=headers)
    r = await client.post(
        f"/v1/received-photos/{row.id}/add",
        json={"diary_id": r.json()["id"], "entry_date": "2026-03-14"},
        headers=headers,
    )
    assert (r.status_code, r.json()["error"]["message"]) == (409, "not_ready")


async def test_add_needs_exactly_one_of_entry_or_day(client, db_session):
    row, headers = await _ready(client, db_session, "box-both@example.com")
    r = await client.post(
        f"/v1/received-photos/{row.id}/add",
        json={"diary_id": str(uuid.uuid4())},
        headers=headers,
    )
    assert r.status_code == 422


async def test_deleting_my_account_deletes_my_received_photos(client, db_session):
    from app.workers.hard_delete import hard_delete_user

    row, _ = await _ready(client, db_session, "box-gone@example.com")
    me = await _user(db_session, "box-gone@example.com")
    past = datetime.now(tz=UTC) - timedelta(days=1)
    await db_session.execute(
        update(User).where(User.id == me.id).values(deleted_at=past, hard_delete_after=past)
    )
    await db_session.commit()
    await hard_delete_user(me.id)
    db_session.expire_all()
    assert await db_session.get(ReceivedPhoto, row.id) is None
    assert await db_session.get(Photo, row.photo_id) is None


async def test_an_entry_of_another_diary_is_refused(client, db_session):
    row, headers = await _ready(client, db_session, "box-wrong-diary@example.com")
    r = await client.post("/v1/diaries", json={"name": "Mine", "timezone": "UTC"}, headers=headers)
    did = r.json()["id"]
    _, other = await _my_diary(client, db_session, "box-wrong-diary-x@example.com")
    entry = await make_entry(db_session, other)
    r = await client.post(
        f"/v1/received-photos/{row.id}/add",
        json={"diary_id": did, "entry_id": str(entry.id)},
        headers=headers,
    )
    assert r.status_code == 404
