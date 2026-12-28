"""Every plan's photo storage limit: what counts, toward whom, and every way in.

Design: docs/superpowers/specs/2026-12-24-photo-storage-limits-design.md.
"""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import replace
from datetime import UTC, datetime

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.security import create_access_token
from app.models import DiaryPermission, Entry, GuestPhoto, Photo, PhotoShare, ReceivedPhoto, User
from app.services.photo_ingest import ingest_photo
from app.services.storage import storage_out
from app.services.tier import PLAN_LIMITS
from tests.fixtures.factories import (
    make_diary,
    make_entry,
    make_entry_photo,
    make_photo,
    make_user,
)
from tests.integration.photo_helpers import jpeg_with_exif, read_fixture
from tests.integration.photo_share_helpers import copy_now, entry_with_photos, send
from tests.integration.sharing_helpers import register, set_tier
from tests.integration.test_photo_imports import (
    FakeGoogle,
    _entry_photos,
    _google,
    _import_row,
    _owner_with_entry,
    _photo,
    _run_worker,
    _start,
    _user,
)

ROOM = 10_000  # bytes, on every plan here, so that no test depends on the real numbers


@pytest.fixture(autouse=True)
def small_plans(monkeypatch):
    for tier, limits in list(PLAN_LIMITS.items()):
        monkeypatch.setitem(PLAN_LIMITS, tier, replace(limits, storage_bytes=ROOM))


@pytest.fixture(autouse=True)
def nothing_queued(monkeypatch):
    monkeypatch.setattr("app.services.photo_shares.queue_shared_photo", lambda rid: None)
    monkeypatch.setattr("app.workers.guest_photos.queue_guest_photo", lambda gid: None)


def _auth(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(str(user.id))}"}


def _jpeg(size: int) -> bytes:
    """A JPEG of exactly *size* bytes, a different file each time."""
    data = jpeg_with_exif()
    assert len(data) <= size
    return (data + uuid.uuid4().bytes + b"\0" * size)[:size]


async def _upload(client, headers, size: int, entry_id=None):
    return await client.post(
        "/v1/photos",
        params={} if entry_id is None else {"entry_id": str(entry_id)},
        content=_jpeg(size),
        headers={**headers, "Content-Type": "image/jpeg"},
    )


async def _used(db, user: User) -> int:
    return (await storage_out(db, user)).used_bytes


async def _photos_of(db, user_id) -> int:
    db.expire_all()
    return (
        await db.execute(select(func.count()).select_from(Photo).where(Photo.user_id == user_id))
    ).scalar_one()


async def _permission(db, diary, user: User) -> DiaryPermission:
    where = (DiaryPermission.diary_id == diary.id, DiaryPermission.user_id == user.id)
    return (await db.execute(select(DiaryPermission).where(*where))).scalar_one()


def _assert_full(r, *, current: int) -> None:
    assert r.status_code == 403, r.text
    detail = r.json()["detail"]
    assert detail["code"] == "tier_limit"
    assert detail["details"]["source"] == "storage"
    assert detail["details"]["limit"] == ROOM
    assert detail["details"]["current"] == current


async def _family(db):
    """A Family owner's diary with one entry, and its editor, who is on Free."""
    owner = await make_user(db, subscription_tier="family")
    editor = await make_user(db, subscription_tier="free")
    diary = await make_diary(db, owner)
    entry = await make_entry(db, diary)
    db.add(DiaryPermission(diary_id=diary.id, user_id=editor.id, role="editor"))
    await db.flush()
    return owner, editor, diary, entry


# ---------------------------------------------------------------------------
# What counts, and toward whom
# ---------------------------------------------------------------------------


async def test_a_photo_on_an_entry_counts_toward_the_diary_owner_only(db_session):
    owner, editor, _, entry = await _family(db_session)
    photo = await make_photo(db_session, user=editor, size_bytes=700)
    assert (await _used(db_session, owner), await _used(db_session, editor)) == (0, 700)
    await make_entry_photo(db_session, entry=entry, photo=photo)
    assert (await _used(db_session, owner), await _used(db_session, editor)) == (700, 0)


async def test_a_photo_on_two_entries_counts_once(db_session):
    owner, _, diary, entry = await _family(db_session)
    photo = await make_photo(db_session, user=owner, size_bytes=700)
    other = await make_entry(db_session, diary)
    await make_entry_photo(db_session, entry=entry, photo=photo)
    await make_entry_photo(db_session, entry=other, photo=photo)
    out = await storage_out(db_session, owner)
    assert (out.used_bytes, out.photos) == (700, 1)


@pytest.mark.parametrize("trash", ["entry", "diary"])
async def test_in_the_trash_it_counts_toward_whose_library_it_is_in(db_session, trash):
    owner, editor, diary, entry = await _family(db_session)
    photo = await make_photo(db_session, user=editor, size_bytes=700)
    await make_entry_photo(db_session, entry=entry, photo=photo)
    (entry if trash == "entry" else diary).deleted_at = datetime.now(UTC)
    await db_session.flush()
    assert (await _used(db_session, owner), await _used(db_session, editor)) == (0, 700)


@pytest.mark.parametrize("now", ["viewer", "removed"])
async def test_the_number_never_tells_of_an_entry_the_person_may_not_know(db_session, now):
    """An editor put a photo on an entry that is just for us, and may not edit any more."""
    owner, editor, diary, entry = await _family(db_session)
    entry.status = "just_us"
    photo = await make_photo(db_session, user=editor, size_bytes=700)
    await make_entry_photo(db_session, entry=entry, photo=photo)
    assert await _used(db_session, editor) == 0  # still an editor: they know it is there
    permission = await _permission(db_session, diary, editor)
    if now == "viewer":
        permission.role = "viewer"
    else:
        await db_session.delete(permission)
    await db_session.flush()
    before = await _used(db_session, editor)
    entry.deleted_at = datetime.now(UTC)
    await db_session.flush()
    assert (before, await _used(db_session, editor)) == (700, 700)  # no change to notice


async def test_a_viewers_photo_on_a_published_entry_still_counts_toward_the_owner(db_session):
    owner, editor, diary, entry = await _family(db_session)
    entry.status = "published"
    photo = await make_photo(db_session, user=editor, size_bytes=700)
    await make_entry_photo(db_session, entry=entry, photo=photo)
    (await _permission(db_session, diary, editor)).role = "viewer"
    await db_session.flush()
    assert (await _used(db_session, owner), await _used(db_session, editor)) == (700, 0)


async def test_deleting_a_photo_makes_room_at_once(client, db_session):
    user = await make_user(db_session)
    await db_session.commit()
    r = await _upload(client, _auth(user), ROOM)
    assert r.status_code == 201, r.text
    _assert_full(await _upload(client, _auth(user), 1_000), current=ROOM)
    assert (
        await client.delete(f"/v1/photos/{r.json()['id']}", headers=_auth(user))
    ).status_code == 204
    assert (await _upload(client, _auth(user), 1_000)).status_code == 201


async def test_the_sum_is_always_the_photos_themselves(db_session):
    """No counter: whatever changes the rows, the next answer is right."""
    owner, editor, diary, entry = await _family(db_session)
    for size in (100, 200, 300):
        photo = await make_photo(db_session, user=editor, size_bytes=size)
        await make_entry_photo(db_session, entry=entry, photo=photo)
    assert await _used(db_session, owner) == 600
    diary.owner_user_id = editor.id  # a hand-over
    await db_session.flush()
    assert (await _used(db_session, owner), await _used(db_session, editor)) == (0, 600)
    await db_session.execute(update(Photo).where(Photo.user_id == editor.id).values(bytes=1))
    assert await _used(db_session, editor) == 3


# ---------------------------------------------------------------------------
# Uploading, and adding to an entry
# ---------------------------------------------------------------------------


async def test_upload_fills_the_plan_exactly_then_is_refused(
    client, db_session, s3_client, photos_bucket
):
    user = await make_user(db_session)
    await db_session.commit()
    uid, headers = user.id, _auth(user)
    assert (await _upload(client, headers, ROOM - 1_000)).status_code == 201
    _assert_full(await _upload(client, headers, 1_001), current=ROOM - 1_000)
    assert (await _upload(client, headers, 1_000)).status_code == 201
    assert await _photos_of(db_session, uid) == 2
    stored = s3_client.list_objects_v2(Bucket=photos_bucket, Prefix=f"{uid}/")["Contents"]
    assert len([o for o in stored if "_thumb" not in o["Key"]]) == 2  # nothing left behind


async def test_two_uploads_at_once_cannot_both_take_the_last_room(
    client, db_engine, db_session, s3_client, photos_bucket
):
    user = await make_user(db_session)
    await db_session.commit()
    factory = async_sessionmaker(db_engine, expire_on_commit=False, class_=AsyncSession)
    size = ROOM - 1_000

    async def upload() -> int:
        async with factory() as s:
            me = await s.get(User, user.id)
            try:
                await ingest_photo(s, owner=me, data=_jpeg(size), source="upload", storage_of=me)
            except HTTPException as e:
                await s.rollback()
                return e.status_code
            await asyncio.sleep(0.2)  # hold it open, so that the other one is past its first check
            await s.commit()
            return 201

    assert sorted(await asyncio.gather(upload(), upload())) == [201, 403]
    uid = user.id
    assert await _photos_of(db_session, uid) == 1
    stored = s3_client.list_objects_v2(Bucket=photos_bucket, Prefix=f"{uid}/")["Contents"]
    assert len([o for o in stored if "_thumb" not in o["Key"]]) == 1


async def test_an_editors_upload_for_an_entry_needs_the_owners_room(client, db_session):
    owner, editor, _, entry = await _family(db_session)
    await make_photo(db_session, user=editor, size_bytes=ROOM)  # the editor's own plan is full
    await db_session.commit()
    headers, entry_id, owner_id = _auth(editor), entry.id, owner.id
    _assert_full(await _upload(client, headers, 1_000), current=ROOM)
    r = await _upload(client, headers, 1_000, entry_id)
    assert r.status_code == 201, r.text
    r = await client.post(
        f"/v1/entries/{entry_id}/photos", json={"photo_id": r.json()["id"]}, headers=headers
    )
    assert r.status_code == 201, r.text

    db_session.expire_all()
    await make_photo(db_session, user=await db_session.get(User, owner_id), size_bytes=ROOM)
    await db_session.commit()
    _assert_full(await _upload(client, headers, 1_000, entry_id), current=ROOM + 1_000)


async def test_upload_for_an_entry_needs_the_right_to_edit_it(client, db_session):
    _, _, _, entry = await _family(db_session)
    stranger = await make_user(db_session)
    await db_session.commit()
    assert (await _upload(client, _auth(stranger), 1_000, entry.id)).status_code == 404


async def test_adding_a_library_photo_to_a_full_owners_entry(client, db_session):
    owner, editor, _, entry = await _family(db_session)
    owners = await make_photo(db_session, user=owner, size_bytes=ROOM)
    editors = await make_photo(db_session, user=editor, size_bytes=1)
    await db_session.commit()
    path, owners_id, editors_id = f"/v1/entries/{entry.id}/photos", owners.id, editors.id
    owner_auth, editor_auth = _auth(owner), _auth(editor)
    r = await client.post(path, json={"photo_id": str(editors_id)}, headers=editor_auth)
    _assert_full(r, current=ROOM)
    # The owner's own photo already counts: putting it on an entry adds nothing.
    r = await client.post(path, json={"photo_id": str(owners_id)}, headers=owner_auth)
    assert r.status_code == 201, r.text


async def test_over_the_limit_everything_stays_and_writing_goes_on(client, db_session):
    """After a move to a smaller plan."""
    owner = await make_user(db_session)
    diary = await make_diary(db_session, owner)
    entry = await make_entry(db_session, diary)
    photo = await make_photo(db_session, user=owner, size_bytes=ROOM * 5)
    await make_entry_photo(db_session, entry=entry, photo=photo)
    await db_session.commit()
    headers, photo_id, diary_id, entry_id = _auth(owner), photo.id, diary.id, entry.id

    _assert_full(await _upload(client, headers, 1_000), current=ROOM * 5)
    listed = (await client.get("/v1/photos", headers=headers)).json()
    assert [p["id"] for p in listed] == [str(photo_id)]
    r = await client.get(f"/v1/entries/{entry_id}", headers=headers)
    assert [p["id"] for p in r.json()["photos"]] == [str(photo_id)]
    r = await client.post(
        f"/v1/diaries/{diary_id}/entries", json={"entry_date": "2026-12-01"}, headers=headers
    )
    assert r.status_code == 201, r.text


# ---------------------------------------------------------------------------
# Google Photos
# ---------------------------------------------------------------------------


async def _fill(db, email: str, size: int) -> None:
    await make_photo(db, user=await _user(db, email), size_bytes=size)
    await db.commit()


async def test_google_import_is_refused_before_the_picker_when_full(client, db_session):
    auth, entry = await _owner_with_entry(client, db_session, "st-gfull")
    await _fill(db_session, "st-gfull@example.com", ROOM)
    fake = FakeGoogle()
    with _google(fake):
        for path in (f"/v1/entries/{entry['id']}/photo-imports", "/v1/photo-imports"):
            _assert_full(await client.post(path, headers=auth), current=ROOM)
    assert fake.sessions == []


async def test_google_import_stops_when_the_storage_fills(client, db_session):
    auth, entry = await _owner_with_entry(client, db_session, "st-gpart", tier="plus")
    picks = [_photo(1, _jpeg(4_000)), _photo(2, _jpeg(8_000)), _photo(3, _jpeg(1_000))]
    fake = FakeGoogle(picks)
    imp = await _start(client, auth, entry["id"], fake)
    await _run_worker(imp["id"], fake)
    row = await _import_row(db_session, imp["id"])
    assert (row.status, row.added_count, row.over_storage) == ("done", 1, 2)
    assert row.failed_names == []
    assert len(fake.downloads) == 2  # the third was not even fetched
    assert len(await _entry_photos(db_session, entry["id"])) == 1
    r = await client.get(f"/v1/entries/{entry['id']}/photo-imports", headers=auth)
    assert r.json()[0]["over_storage"] == 2


async def test_an_editors_google_import_uses_the_owners_room(client, db_session, monkeypatch):
    from tests.integration.test_photo_imports import _connect_photos

    _, entry = await _owner_with_entry(
        client, db_session, "st-gown", connected=False, tier="family"
    )
    headers = await register(client, "st-ged@example.com")
    await _connect_photos(db_session, "st-ged@example.com")
    editor = await _user(db_session, "st-ged@example.com")
    db_session.add(
        DiaryPermission(diary_id=uuid.UUID(entry["diary_id"]), user_id=editor.id, role="editor")
    )
    await _fill(db_session, "st-ged@example.com", ROOM)
    fake = FakeGoogle([_photo(1, read_fixture("sample.jpg"))])
    # Room for exactly this one photo, whatever its size.
    size = len(read_fixture("sample.jpg"))
    await set_tier("st-gown@example.com", "family")
    monkeypatch.setitem(
        PLAN_LIMITS, "family", replace(PLAN_LIMITS["family"], storage_bytes=size)
    )
    imp = await _start(client, headers, entry["id"], fake)
    await _run_worker(imp["id"], fake)
    row = await _import_row(db_session, imp["id"])
    assert (row.added_count, row.over_storage) == (1, 0)


# ---------------------------------------------------------------------------
# Guests
# ---------------------------------------------------------------------------


async def test_a_guest_is_told_nothing_about_the_plan(client, db_session):
    from tests.integration.test_public_guest_photos import _live_request, _sender
    from tests.integration.test_public_guest_photos import _upload as guest_upload

    _, _, token = await _live_request(client, "st-guest@example.com")
    secret = await _sender(client, token)
    await guest_upload(client, token, secret)  # with room it goes in
    await _fill(db_session, "st-guest@example.com", ROOM)
    r = await guest_upload(client, token, secret, expect=409)
    assert r.json()["error"]["message"] == "diary_full"
    for word in ("plan", "storage", "tier", "limit", str(ROOM)):
        assert word not in r.text.lower()


async def test_waiting_guest_photos_take_room_from_the_next_guest(client, db_session):
    from tests.integration.test_public_guest_photos import _live_request, _sender
    from tests.integration.test_public_guest_photos import _upload as guest_upload

    _, _, token = await _live_request(client, "st-wait@example.com")
    secret = await _sender(client, token)
    await guest_upload(client, token, secret)
    await db_session.execute(update(GuestPhoto).values(bytes=ROOM))
    await db_session.commit()
    await guest_upload(client, token, secret, expect=409)
    owner = await _user(db_session, "st-wait@example.com")
    assert await _used(db_session, owner) == 0  # they count only once added


async def test_adding_a_guest_photo_when_full_keeps_it_waiting(client, db_session):
    from tests.integration.test_public_guest_photos import (
        _live_request,
        _process,
        _sender,
    )
    from tests.integration.test_public_guest_photos import _upload as guest_upload

    headers, _, token = await _live_request(client, "st-gadd@example.com")
    secret = await _sender(client, token)
    await guest_upload(client, token, secret)
    gid = (await db_session.execute(select(GuestPhoto.id))).scalar_one()
    await _process(gid)
    await _fill(db_session, "st-gadd@example.com", ROOM)
    path, body = f"/v1/guest-photos/{gid}/add", {"entry_date": "2026-12-01"}
    _assert_full(await client.post(path, json=body, headers=headers), current=ROOM)
    db_session.expire_all()
    assert (await db_session.get(GuestPhoto, gid)).status == "ready"
    entries = select(func.count()).select_from(Entry)
    assert (await db_session.execute(entries)).scalar_one() == 0  # no empty entry left behind


# ---------------------------------------------------------------------------
# Photos another parent sends
# ---------------------------------------------------------------------------


async def test_a_sent_link_stays_unopened_when_there_is_no_room(client, db_session):
    from tests.integration.party_helpers import _owner

    owner, did = await _owner(client, "st-sender@example.com", name="Sam")
    entry, photos = await entry_with_photos(db_session, did, n=2)  # 1,024 bytes each
    token = (await send(client, owner, entry, photos))["url_token"]
    headers = await register(client, "st-recipient@example.com")
    await _fill(db_session, "st-recipient@example.com", ROOM - 2_047)
    r = await client.post("/v1/photo-shares/claim", json={"token": token}, headers=headers)
    _assert_full(r, current=ROOM - 2_047)
    share = (await db_session.execute(select(PhotoShare))).scalar_one()
    await db_session.refresh(share)
    assert share.claimed_at is None

    await db_session.execute(
        update(Photo).where(Photo.bytes == ROOM - 2_047).values(bytes=ROOM - 2_048)
    )
    await db_session.commit()
    r = await client.post("/v1/photo-shares/claim", json={"token": token}, headers=headers)
    assert r.status_code == 200, r.text


async def test_a_sent_photo_into_a_full_owners_diary_stays_in_the_box(client, db_session):
    from tests.integration.photo_share_helpers import received_photo

    row, headers, _ = await received_photo(client, db_session, "st-box@example.com")
    rid = row.id
    await copy_now(rid)
    db_session.expire_all()
    me = await _user(db_session, "st-box@example.com")
    owner = await make_user(db_session, subscription_tier="family", display_name="Kim")
    diary = await make_diary(db_session, owner)
    entry = await make_entry(db_session, diary)
    db_session.add(DiaryPermission(diary_id=diary.id, user_id=me.id, role="editor"))
    await make_photo(db_session, user=owner, size_bytes=ROOM)
    await db_session.commit()
    r = await client.post(
        f"/v1/received-photos/{rid}/add",
        json={"diary_id": str(diary.id), "entry_id": str(entry.id)},
        headers=headers,
    )
    _assert_full(r, current=ROOM)
    db_session.expire_all()
    assert (await db_session.get(ReceivedPhoto, rid)).status == "ready"


# ---------------------------------------------------------------------------
# What people see
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("size", "near", "full"),
    [(ROOM * 9 // 10 - 1, False, False), (ROOM * 9 // 10, True, False), (ROOM, True, True)],
)
async def test_my_plan_says_how_much_is_used(client, db_session, size, near, full):
    user = await make_user(db_session)
    await make_photo(db_session, user=user, size_bytes=size)
    await db_session.commit()
    r = await client.get("/v1/auth/me/plan", headers=_auth(user))
    assert r.json()["storage"] == {
        "used_bytes": size,
        "limit_bytes": ROOM,
        "photos": 1,
        "near_full": near,
        "full": full,
    }


async def test_an_entrys_storage_is_the_owners_and_only_editors_see_it(client, db_session):
    owner, editor, _, entry = await _family(db_session)
    stranger = await make_user(db_session)
    await make_photo(db_session, user=owner, size_bytes=ROOM)
    await db_session.commit()
    path = f"/v1/entries/{entry.id}/photo-storage"
    r = await client.get(path, headers=_auth(editor))
    # Whether there is room, and nothing about how much the owner keeps.
    assert (r.status_code, r.json()) == (200, {"near_full": True, "full": True})
    assert (await client.get(path, headers=_auth(stranger))).status_code == 404


async def test_the_plans_are_public_and_come_from_the_limits(client):
    r = await client.get("/v1/plans")
    assert r.status_code == 200
    assert [(p["tier"], p["storage_bytes"]) for p in r.json()] == [
        (tier, limits.storage_bytes) for tier, limits in PLAN_LIMITS.items()
    ]


async def test_a_photo_sent_again_is_not_refused_for_the_room_it_took_itself(client, db_session):
    """Its first answer was lost: the photo is stored, and now the storage is full."""
    headers = await register(client, "storage-again@example.com")
    extra = {"Content-Type": "image/jpeg", "X-Upload-Id": str(uuid.uuid4())}
    first = await client.post("/v1/photos", content=_jpeg(ROOM), headers={**headers, **extra})
    assert first.status_code == 201, first.text
    again = await client.post("/v1/photos", content=_jpeg(ROOM), headers={**headers, **extra})
    assert (again.status_code, again.json()["id"]) == (201, first.json()["id"])
    other = {**headers, **extra, "X-Upload-Id": str(uuid.uuid4())}
    assert (await client.post("/v1/photos", content=_jpeg(ROOM), headers=other)).status_code == 403
