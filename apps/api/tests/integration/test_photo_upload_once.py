"""One picked photo is stored and attached once, however many times its request arrives.

A phone that loses its connection can miss the answer to a request that worked. The web
app then sends the photo again with the same X-Upload-Id.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import date

from sqlalchemy import func, select, update

from app.models import EntryPhoto, Photo, User
from tests.integration.photo_helpers import another, read_fixture, register_and_login, upload_photo


async def _send(client, headers, upload_id: str | None, body: bytes | None = None):
    extra = {"X-Upload-Id": upload_id} if upload_id is not None else {}
    return await client.post(
        "/v1/photos",
        content=body or read_fixture("sample.jpg"),
        headers={**headers, "Content-Type": "image/jpeg", **extra},
    )


async def _photo_count(db_session) -> int:
    return (await db_session.execute(select(func.count()).select_from(Photo))).scalar_one()


def _keys(s3_client, bucket) -> set[str]:
    return {o["Key"] for o in s3_client.list_objects_v2(Bucket=bucket).get("Contents", [])}


async def test_the_same_upload_sent_again_gives_back_the_first_photo(
    client, db_session, s3_client, photos_bucket
):
    headers = await register_and_login(client, "again@example.com")
    upload_id = str(uuid.uuid4())
    first = await _send(client, headers, upload_id)
    assert first.status_code == 201, first.text
    stored = _keys(s3_client, photos_bucket)

    second = await _send(client, headers, upload_id)

    assert second.status_code == 201, second.text
    assert second.json() == first.json()
    assert await _photo_count(db_session) == 1
    assert _keys(s3_client, photos_bucket) == stored


async def test_asking_with_an_empty_body_finds_a_stored_photo_and_stores_nothing(
    client, db_session
):
    """What the app sends before it sends an interrupted photo again."""
    headers = await register_and_login(client, "ask@example.com")
    upload_id = str(uuid.uuid4())

    async def ask():
        return await client.post(
            "/v1/photos",
            content=b"",
            headers={
                **headers,
                "Content-Type": "application/octet-stream",
                "X-Upload-Id": upload_id,
            },
        )

    missing = await ask()
    assert missing.status_code == 415, missing.text
    assert await _photo_count(db_session) == 0
    first = await _send(client, headers, upload_id)
    found = await ask()
    assert found.status_code == 201, found.text
    assert found.json() == first.json()
    assert await _photo_count(db_session) == 1


async def test_two_copies_of_one_upload_at_once_store_one_photo(
    client, db_session, s3_client, photos_bucket, monkeypatch
):
    """The app gave up on a request the server was still working on. Both copies pass the
    first look, so only the unique index can stop the second."""
    from app.routers.v1 import photos

    headers = await register_and_login(client, "race@example.com")
    before = _keys(s3_client, photos_bucket)
    real, looks = photos._photo_of_upload, 0

    async def blind_at_first(*args):
        nonlocal looks
        looks += 1
        return None if looks <= 2 else await real(*args)

    async def never(*args):
        return None

    monkeypatch.setattr(photos, "_photo_of_upload", blind_at_first)
    # That it is the same file is another rule (test_skip_photos_you_have.py): not here.
    monkeypatch.setattr(photos, "_photo_you_have", never)
    upload_id = str(uuid.uuid4())
    a, b = await asyncio.gather(
        _send(client, headers, upload_id), _send(client, headers, upload_id)
    )

    assert (a.status_code, b.status_code) == (201, 201), (a.text, b.text)
    assert looks == 3
    assert a.json()["id"] == b.json()["id"]
    assert await _photo_count(db_session) == 1
    # The losing copy's encrypted files are gone too.
    new = _keys(s3_client, photos_bucket) - before
    assert new and all(a.json()["id"] in key for key in new)


async def test_different_uploads_of_different_files_are_different_photos(client, db_session):
    headers = await register_and_login(client, "twice@example.com")
    ids = {
        (await _send(client, headers, upload_id, another(read_fixture("sample.jpg")))).json()["id"]
        for upload_id in (str(uuid.uuid4()), str(uuid.uuid4()), None, None)
    }
    assert len(ids) == 4
    assert await _photo_count(db_session) == 4


async def test_an_upload_id_belongs_to_one_account(client, db_session):
    upload_id = str(uuid.uuid4())
    one = await register_and_login(client, "one@example.com")
    two = await register_and_login(client, "two@example.com")
    a = await _send(client, one, upload_id)
    b = await _send(client, two, upload_id)
    assert (a.status_code, b.status_code) == (201, 201)
    assert a.json()["id"] != b.json()["id"]


async def test_a_deleted_photo_can_be_uploaded_again_with_its_id(client):
    headers = await register_and_login(client, "deleted@example.com")
    upload_id = str(uuid.uuid4())
    first = (await _send(client, headers, upload_id)).json()["id"]
    assert (await client.delete(f"/v1/photos/{first}", headers=headers)).status_code == 204
    again = await _send(client, headers, upload_id)
    assert again.status_code == 201, again.text
    assert again.json()["id"] != first


async def test_an_upload_id_that_is_not_a_uuid_is_refused(client, db_session):
    headers = await register_and_login(client, "bad-id@example.com")
    r = await _send(client, headers, "my-holiday-photo")
    assert r.status_code == 422, r.text
    assert await _photo_count(db_session) == 0


async def _entry(client, headers) -> str:
    diary = await client.post(
        "/v1/diaries", json={"name": "Once", "timezone": "UTC"}, headers=headers
    )
    r = await client.post(
        f"/v1/diaries/{diary.json()['id']}/entries",
        json={"entry_date": str(date.today())},
        headers=headers,
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _attach(client, headers, entry_id: str, photo_id: str):
    return await client.post(
        f"/v1/entries/{entry_id}/photos", json={"photo_id": photo_id}, headers=headers
    )


async def test_attaching_again_after_a_lost_answer_works_on_a_full_entry(client, db_session):
    """Free: one photo per entry. The repeat must not be told the entry is full of itself."""
    headers = await register_and_login(client, "attach-again@example.com")
    entry_id = await _entry(client, headers)
    photo_id = await upload_photo(client, headers, read_fixture("sample.jpg"))
    assert (await _attach(client, headers, entry_id, photo_id)).status_code == 201
    assert (await _attach(client, headers, entry_id, photo_id)).status_code == 201
    count = select(func.count()).select_from(EntryPhoto)
    assert (await db_session.execute(count)).scalar_one() == 1


async def _attach_while_the_first_is_unfinished(client, db_session, headers):
    """Hold the entry with the first attach saved but not committed, send the same attach
    again, then commit the first."""
    entry_id = await _entry(client, headers)
    photo_id = await upload_photo(client, headers, read_fixture("sample.jpg"))

    from app.routers.v1.entries import lock_live_entry

    await lock_live_entry(db_session, uuid.UUID(entry_id))
    db_session.add(EntryPhoto(entry_id=uuid.UUID(entry_id), photo_id=uuid.UUID(photo_id)))
    await db_session.flush()
    second = asyncio.create_task(_attach(client, headers, entry_id, photo_id))
    await asyncio.sleep(0.5)
    assert not second.done(), "the second attach must wait for the first"
    await db_session.commit()
    r = await second
    rows = (
        await db_session.execute(
            select(func.count())
            .select_from(EntryPhoto)
            .where(EntryPhoto.entry_id == uuid.UUID(entry_id))
        )
    ).scalar_one()
    return r, rows


async def test_the_same_attach_twice_at_once_on_free_is_not_refused(client, db_session):
    headers = await register_and_login(client, "attach-race@example.com")
    r, rows = await _attach_while_the_first_is_unfinished(client, db_session, headers)
    assert (r.status_code, rows) == (201, 1), r.text


async def test_the_same_attach_twice_at_once_without_a_limit_is_not_an_error(client, db_session):
    headers = await register_and_login(client, "attach-race-plus@example.com")
    await db_session.execute(
        update(User).where(User.email == "attach-race-plus@example.com").values(
            subscription_tier="plus"
        )
    )
    await db_session.commit()
    r, rows = await _attach_while_the_first_is_unfinished(client, db_session, headers)
    assert (r.status_code, rows) == (201, 1), r.text


async def test_two_photos_at_once_on_free_still_fill_one_place(client, db_session):
    headers = await register_and_login(client, "attach-cap@example.com")
    entry_id = await _entry(client, headers)
    pids = [
        await upload_photo(client, headers, another(read_fixture("sample.jpg"))) for _ in range(2)
    ]
    answers = await asyncio.gather(*(_attach(client, headers, entry_id, p) for p in pids))
    assert sorted(r.status_code for r in answers) == [201, 403]
