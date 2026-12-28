"""A photo someone uploaded before is not stored again (docs/superpowers/specs/
2026-12-27-skip-photos-you-have-design.md)."""

from __future__ import annotations

import asyncio
import io
import uuid

import piexif
from sqlalchemy import func, select, update

from app.models import EntryPhoto, Photo, User
from app.services.photo_ingest import ingest_photo
from app.services.tier import limits_for
from tests.integration.photo_helpers import jpeg_with_exif, register_and_login
from tests.integration.test_photo_upload_once import _attach, _entry, _keys, _photo_count

PICTURE = jpeg_with_exif()
FREE = limits_for("free").storage_bytes


async def _pick(client, headers, body: bytes = PICTURE, entry_id: str | None = None):
    """One pick of a file: a new upload id each time, as the app does."""
    return await client.post(
        "/v1/photos" + (f"?entry_id={entry_id}" if entry_id else ""),
        content=body,
        headers={**headers, "Content-Type": "image/jpeg", "X-Upload-Id": str(uuid.uuid4())},
    )


async def _user(db_session, email: str) -> User:
    return (await db_session.execute(select(User).where(User.email == email))).scalar_one()


async def test_the_same_file_picked_again_gives_the_photo_you_have(
    client, db_session, s3_client, photos_bucket
):
    headers = await register_and_login(client, "have@example.com")
    first = await _pick(client, headers)
    assert (first.status_code, first.json()["already_in_library"]) == (201, False), first.text
    stored = _keys(s3_client, photos_bucket)

    again = await _pick(client, headers)

    assert again.status_code == 201, again.text
    assert again.json() == {**first.json(), "already_in_library": True}
    assert await _photo_count(db_session) == 1
    assert _keys(s3_client, photos_bucket) == stored


async def test_an_iphones_new_note_in_the_file_does_not_make_it_another_photo(
    client, db_session
):
    """Each pick in a browser gives a file with another maker's note, and the same picture."""
    headers = await register_and_login(client, "iphone@example.com")

    def picked(note: bytes) -> bytes:
        exif = piexif.load(PICTURE)
        exif["Exif"][piexif.ExifIFD.MakerNote] = note
        out = io.BytesIO()
        piexif.insert(piexif.dump(exif), PICTURE, out)
        return out.getvalue()

    one, two = picked(b"A" * 36), picked(b"B" * 36)
    assert one != two
    first, again = await _pick(client, headers, one), await _pick(client, headers, two)
    assert again.json() == {**first.json(), "already_in_library": True}
    assert await _photo_count(db_session) == 1


async def test_the_zone_it_is_picked_in_does_not_make_it_another_photo(client, db_session):
    """Its time names no zone, so it is read in the diary's or the person's."""
    headers = await register_and_login(client, "zones@example.com")
    first = await _pick(client, headers)
    await client.patch("/v1/auth/me", json={"time_zone": "Pacific/Auckland"}, headers=headers)
    in_the_library = await _pick(client, headers)
    in_a_diary = await _pick(client, headers, entry_id=await _entry(client, headers))  # UTC
    for again in (in_the_library, in_a_diary):
        assert again.json() == {**first.json(), "already_in_library": True}
    assert await _photo_count(db_session) == 1


async def test_a_file_one_byte_different_is_another_photo(client, db_session):
    headers = await register_and_login(client, "byte@example.com")
    await _pick(client, headers)
    other = await _pick(client, headers, PICTURE + b"\0")
    assert other.json()["already_in_library"] is False
    assert await _photo_count(db_session) == 2


async def test_one_upload_arriving_twice_is_not_called_a_photo_you_had(client):
    """Its first answer was lost. To the person this is the photo they are adding now."""
    headers = await register_and_login(client, "lost@example.com")
    same_pick = {**headers, "Content-Type": "image/jpeg", "X-Upload-Id": str(uuid.uuid4())}
    answers = [
        (await client.post("/v1/photos", content=body, headers=same_pick)).json()
        for body in (PICTURE, PICTURE, b"")
    ]
    assert answers[0] == answers[1] == answers[2]
    assert answers[0]["already_in_library"] is False


async def test_nobody_is_told_that_someone_else_has_a_photo(client, db_session):
    one = await register_and_login(client, "one-has@example.com")
    two = await register_and_login(client, "two-has@example.com")
    a, b = await _pick(client, one), await _pick(client, two)
    assert b.json()["already_in_library"] is False
    assert a.json()["id"] != b.json()["id"]
    prints = (await db_session.execute(select(Photo.fingerprint))).scalars().all()
    assert len(set(prints)) == 2 and None not in prints


async def test_two_at_the_same_moment_store_one_and_log_no_fingerprint(
    client, db_session, s3_client, photos_bucket, monkeypatch, postgres_container
):
    """Neither sees the other when it looks, so only the unique index can stop the second."""
    from app.routers.v1 import photos

    headers = await register_and_login(client, "moment@example.com")
    before = _keys(s3_client, photos_bucket)
    real, looks = photos._photo_you_have, 0

    async def blind_at_first(*args):
        nonlocal looks
        looks += 1
        return None if looks <= 2 else await real(*args)

    monkeypatch.setattr(photos, "_photo_you_have", blind_at_first)
    answers = await asyncio.gather(_pick(client, headers), _pick(client, headers))

    assert [r.status_code for r in answers] == [201, 201], [r.text for r in answers]
    assert looks == 3
    assert len({r.json()["id"] for r in answers}) == 1
    assert sorted(r.json()["already_in_library"] for r in answers) == [False, True]
    assert await _photo_count(db_session) == 1
    # The second one's encrypted files are gone too.
    new = _keys(s3_client, photos_bucket) - before
    assert new and all(answers[0].json()["id"] in key for key in new)
    # PostgreSQL logs the values of a refused duplicate, and its log is collected.
    kept = (await db_session.execute(select(Photo.fingerprint))).scalar_one()
    logged = b"".join(postgres_container.get_logs()).decode(errors="replace")
    assert kept.hex() not in logged


async def test_a_deleted_photo_picked_again_is_a_new_photo_and_on_no_entry(client, db_session):
    headers = await register_and_login(client, "gone@example.com")
    entry_id = await _entry(client, headers)
    first = (await _pick(client, headers)).json()["id"]
    assert (await _attach(client, headers, entry_id, first)).status_code == 201
    assert (await client.delete(f"/v1/photos/{first}", headers=headers)).status_code == 204

    again = await _pick(client, headers)

    assert again.status_code == 201, again.text
    assert again.json()["already_in_library"] is False
    assert again.json()["id"] != first
    old = await db_session.get(Photo, uuid.UUID(first))
    assert old is not None and old.deleted_at is not None
    entry = (await client.get(f"/v1/entries/{entry_id}", headers=headers)).json()
    assert entry["photos"] == []
    # And the new one is the one they have from now on.
    assert (await _pick(client, headers)).json()["id"] == again.json()["id"]


async def test_on_an_entry_it_is_added_once_and_says_when_it_was_there(client, db_session):
    headers = await register_and_login(client, "entry@example.com")
    entry_id = await _entry(client, headers)
    first = (await _pick(client, headers)).json()["id"]

    again = await _pick(client, headers, entry_id=entry_id)
    assert (again.json()["id"], again.json()["already_in_library"]) == (first, True)
    added = await _attach(client, headers, entry_id, first)
    assert (added.status_code, added.json()["already_on_entry"]) == (201, False), added.text
    repeat = await _attach(client, headers, entry_id, first)
    assert (repeat.status_code, repeat.json()["already_on_entry"]) == (201, True), repeat.text

    links = select(func.count()).select_from(EntryPhoto)
    assert (await db_session.execute(links)).scalar_one() == 1


async def test_a_photo_you_have_is_not_refused_when_the_storage_is_full(client, db_session):
    headers = await register_and_login(client, "full@example.com")
    entry_id = await _entry(client, headers)
    first = (await _pick(client, headers)).json()["id"]
    await db_session.execute(update(Photo).values(bytes=FREE))
    await db_session.commit()

    refused = await _pick(client, headers, PICTURE + b"new")
    assert refused.status_code == 403, refused.text
    again = await _pick(client, headers, entry_id=entry_id)
    assert (again.status_code, again.json()["id"]) == (201, first), again.text
    assert (await _attach(client, headers, entry_id, first)).status_code == 201
    plan = (await client.get("/v1/auth/me/plan", headers=headers)).json()
    assert (plan["storage"]["used_bytes"], plan["storage"]["photos"]) == (FREE, 1)


async def test_a_twin_that_just_took_the_last_room_is_found_after_all(
    client, db_session, monkeypatch
):
    from app.routers.v1 import photos

    headers = await register_and_login(client, "last-room@example.com")
    first = (await _pick(client, headers)).json()["id"]
    await db_session.execute(update(Photo).values(bytes=FREE))
    await db_session.commit()
    real, looks = photos._photo_you_have, 0

    async def blind_at_first(*args):
        nonlocal looks
        looks += 1
        return None if looks == 1 else await real(*args)

    monkeypatch.setattr(photos, "_photo_you_have", blind_at_first)
    again = await _pick(client, headers)
    assert (again.status_code, looks) == (201, 2), again.text
    assert (again.json()["id"], again.json()["already_in_library"]) == (first, True)


async def test_photos_that_came_another_way_are_not_matched(client, db_session):
    """From a guest, another parent or Google: they keep no fingerprint at all."""
    headers = await register_and_login(client, "ways@example.com")
    me = await _user(db_session, "ways@example.com")
    for source in ("guest", "shared", "google_photos"):
        await ingest_photo(db_session, owner=me, data=PICTURE, source=source, storage_of=None)
    await db_session.commit()
    prints = (await db_session.execute(select(Photo.fingerprint))).scalars().all()
    assert prints == [None, None, None]

    mine = await _pick(client, headers)
    assert (mine.status_code, mine.json()["already_in_library"]) == (201, False), mine.text


async def test_photos_from_before_stay_and_are_not_matched(client, db_session):
    """Two copies from before the release: neither is touched, and a third pick is stored."""
    headers = await register_and_login(client, "before@example.com")
    for extra in (b"1", b"2"):
        await _pick(client, headers, PICTURE + extra)
    await db_session.execute(update(Photo).values(fingerprint=None))
    await db_session.commit()
    assert (await _pick(client, headers, PICTURE + b"1")).json()["already_in_library"] is False
    assert (await _pick(client, headers, PICTURE + b"1")).json()["already_in_library"] is True
    assert await _photo_count(db_session) == 3
