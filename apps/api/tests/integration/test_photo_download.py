"""Several photos at once out of the library, as one zip file (row 156, step two).

Design: docs/superpowers/specs/2026-12-30-photo-manager-step-2-design.md § Downloading.
"""

from __future__ import annotations

import asyncio
import io
import uuid
import zipfile
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest
from botocore.exceptions import EndpointConnectionError
from sqlalchemy import select, update

from app.core.dependencies import get_redis
from app.models import Photo, User
from app.services import photo_download as dl
from app.services import zip_stream as zs
from tests.integration.photo_helpers import another, jpeg_with_exif, upload_photo
from tests.integration.talk_helpers import auth
from tests.integration.test_photo_library import _photos, f, refreshed  # noqa: F401  # fixtures

LA = "America/Los_Angeles"
pytestmark = pytest.mark.usefixtures("photos_bucket")


async def _ticket(client, who, ids):
    return await client.post(
        "/v1/photos/download",
        json={"photo_ids": [str(i) for i in ids], "time_zone": LA},
        headers=auth(who),
    )


async def _file(client, ticket: str):
    """What the browser sends: a form, without signing in."""
    return await client.post("/v1/photos/download/file", data={"ticket": ticket})


async def _zip(client, who, ids) -> zipfile.ZipFile:
    r = await _ticket(client, who, ids)
    assert r.status_code == 200, r.text
    r = await _file(client, r.json()["ticket"])
    assert (r.status_code, r.headers["content-type"]) == (200, "application/zip"), r.text
    z = zipfile.ZipFile(io.BytesIO(r.content))
    assert z.testzip() is None
    return z


def _why(r) -> str:
    return f"{r.status_code} {r.json()['detail']['code']}"


async def _upload(client, who, n: int, **exif) -> tuple[list[str], list[bytes]]:
    files = [another(jpeg_with_exif(**exif)) for _ in range(n)]
    return [await upload_photo(client, auth(who), one) for one in files], files


async def test_the_files_as_they_were_uploaded(client, f):  # noqa: F811
    ids, files = await _upload(client, f.owner, 2, taken="2026:12:14 20:30:05", offset="-08:00")
    # The family's own date, which for some hours isn't the one in UTC (or even its year).
    days = {datetime.now(ZoneInfo(LA)).date()}
    r = await _file(client, (await _ticket(client, f.owner, ids)).json()["ticket"])
    days.add(datetime.now(ZoneInfo(LA)).date())
    assert r.headers["content-disposition"] in {
        f'attachment; filename="Perfect Day photos {day}.zip"' for day in days
    }
    assert r.headers["cache-control"] == "private, no-store"
    z = zipfile.ZipFile(io.BytesIO(r.content))
    # Named by when they were taken, here; two of the same second stay two.
    assert z.namelist() == ["2026-12-14 20.30.05.jpg", "2026-12-14 20.30.05 (2).jpg"]
    assert sorted(z.read(n) for n in z.namelist()) == sorted(files)  # place and time are in them
    assert z.infolist()[0].date_time == (2026, 12, 14, 20, 30, 4)  # zip counts in twos
    assert all(i.compress_type == zipfile.ZIP_STORED for i in z.infolist())
    # Sizes are in front of each photo: some programs can't open the file otherwise.
    assert not any(i.flag_bits & 0x08 for i in z.infolist())


async def test_a_changed_date_is_in_the_name_not_in_the_file(client, db_session, f):  # noqa: F811
    (pid, none), files = await _upload(client, f.owner, 2)
    r = await client.post(
        "/v1/photos/date",
        json={"photo_ids": [pid], "day": "1900-06-03", "time": "08:00", "time_zone": LA},
        headers=auth(f.owner),
    )
    assert r.status_code == 204, r.text
    await db_session.execute(update(Photo).where(Photo.id == uuid.UUID(none)).values(taken_at=None))
    await db_session.commit()
    z = await _zip(client, f.owner, [none, pid])
    assert z.namelist() == ["1900-06-03 08.00.00.jpg", "No date.jpg"]
    assert z.read("1900-06-03 08.00.00.jpg") == files[0]
    assert z.infolist()[0].date_time[0] == 1980  # a zip knows no earlier year


async def test_a_ticket_works_once(client, f):  # noqa: F811
    ids, _ = await _upload(client, f.owner, 1)
    ticket = (await _ticket(client, f.owner, ids)).json()["ticket"]
    assert (await _file(client, ticket)).status_code == 200
    assert _why(await _file(client, ticket)) == "410 download_expired"
    assert _why(await _file(client, "made-up")) == "410 download_expired"
    assert _why(await client.post("/v1/photos/download/file")) == "410 download_expired"
    assert (await client.get("/v1/photos/download/file")).status_code != 200


async def test_a_ticket_is_kept_five_minutes_and_not_in_the_clear(client, f):  # noqa: F811
    ids, _ = await _upload(client, f.owner, 1)
    ticket = (await _ticket(client, f.owner, ids)).json()["ticket"]
    keys = [k async for k in get_redis().scan_iter("download:ticket:*")]
    assert not any(ticket in k for k in keys)
    left = [await get_redis().ttl(k) for k in keys]
    assert left and all(0 < n <= 300 for n in left)


async def test_only_their_own_live_photos(client, db_session, f):  # noqa: F811
    (mine,), (theirs,) = await _photos(db_session, f.owner), await _photos(db_session, f.mary)
    assert (await _ticket(client, f.owner, [mine.id, theirs.id])).status_code == 404
    await client.post(
        "/v1/photos/delete", json={"photo_ids": [str(mine.id)]}, headers=auth(f.owner)
    )
    assert (await _ticket(client, f.owner, [mine.id])).status_code == 404
    for n in (0, 201):
        assert (await _ticket(client, f.owner, [uuid.uuid4()] * n)).status_code == 422


async def test_deleted_or_account_closed_before_it_starts(client, db_session, f):  # noqa: F811
    ids, _ = await _upload(client, f.owner, 2)
    tickets = [(await _ticket(client, f.owner, ids)).json()["ticket"] for _ in range(2)]
    await client.post("/v1/photos/delete", json={"photo_ids": ids[:1]}, headers=auth(f.owner))
    z = zipfile.ZipFile(io.BytesIO((await _file(client, tickets[0])).content))
    assert len(z.namelist()) == 1
    await db_session.execute(
        update(User).where(User.id == f.owner.id).values(deleted_at=datetime.now(UTC))
    )
    await db_session.commit()
    assert _why(await _file(client, tickets[1])) == "410 download_expired"


async def test_one_that_cannot_be_read_is_named(client, db_session, f, s3_client, photos_bucket):  # noqa: F811
    ids, _ = await _upload(client, f.owner, 2, taken="2026:12:14 20:30:05", offset="-08:00")
    key = await db_session.scalar(select(Photo.s3_key).where(Photo.id == uuid.UUID(ids[0])))
    s3_client.delete_object(Bucket=photos_bucket, Key=key)
    z = await _zip(client, f.owner, ids)
    assert len(z.namelist()) == 2 and z.namelist()[-1] == "Photos left out.txt"
    left = z.read("Photos left out.txt").decode()
    assert "2026-12-14 20.30.05" in left and left.count(".jpg") == 1


async def test_a_store_that_is_down_breaks_it_off(client, f, monkeypatch):  # noqa: F811
    """Never a whole-looking file without the photos. And they can try again at once."""
    ids, _ = await _upload(client, f.owner, 2)
    ticket = (await _ticket(client, f.owner, ids)).json()["ticket"]

    def down(*_):
        raise EndpointConnectionError(endpoint_url="http://store")

    with monkeypatch.context() as m:
        m.setattr(zs, "read_object", down)
        with pytest.raises(EndpointConnectionError):
            await _file(client, ticket)
    assert len((await _zip(client, f.owner, ids)).namelist()) == 2


async def test_one_at_a_time_for_each_person(client, db_session, f):  # noqa: F811
    ids, _ = await _upload(client, f.owner, 1)
    ticket = (await _ticket(client, f.owner, ids)).json()["ticket"]
    first = await zs.take_turn(f.owner.id)
    assert first is not None and await zs.take_turn(f.owner.id) is None
    r = await _ticket(client, f.owner, ids)
    assert (r.status_code, r.json()["detail"]["code"]) == (409, "download_running")
    assert _why(await _file(client, ticket)) == "409 download_running"
    assert (await zs.take_turn(f.mary.id)) is not None  # not hers

    # Closed half way, as when the browser gives up: the turn is free again.
    files = await dl.files_of(db_session, f.owner.id, [uuid.UUID(ids[0])], UTC)
    parts = zs.zip_parts(first, files)
    assert await anext(parts)
    await parts.aclose()
    assert await zs.take_turn(f.owner.id) is not None


async def test_a_paused_download_keeps_its_turn(client, db_session, f, monkeypatch):  # noqa: F811
    monkeypatch.setattr(zs, "TURN_SECONDS", 1)
    ids, _ = await _upload(client, f.owner, 1)
    files = await dl.files_of(db_session, f.owner.id, [uuid.UUID(ids[0])], UTC)
    turn = await zs.take_turn(f.owner.id)
    parts = zs.zip_parts(turn, files)
    await anext(parts)
    await asyncio.sleep(1.6)  # nobody asks for more
    assert await zs.take_turn(f.owner.id) is None
    # A turn that went to another download isn't kept alive by this one.
    await get_redis().set(zs._turn_key(f.owner.id), "another", ex=1)
    await asyncio.sleep(1.3)
    assert await zs.take_turn(f.owner.id) is not None
    await parts.aclose()


async def test_a_photo_with_a_broken_key_is_named_too(client, db_session, f):  # noqa: F811
    ids, _ = await _upload(client, f.owner, 2)
    await db_session.execute(
        update(Photo).where(Photo.id == uuid.UUID(ids[0])).values(dek_ciphertext=b"\x09broken")
    )
    await db_session.commit()
    names = (await _zip(client, f.owner, ids)).namelist()
    assert len(names) == 2 and names[-1] == "Photos left out.txt"


async def test_signed_out_everywhere_ends_a_ticket(client, db_session, f):  # noqa: F811
    ids, _ = await _upload(client, f.owner, 1)
    ticket = (await _ticket(client, f.owner, ids)).json()["ticket"]
    await db_session.execute(
        update(User).where(User.id == f.owner.id).values(session_version=User.session_version + 1)
    )
    await db_session.commit()
    assert _why(await _file(client, ticket)) == "410 download_expired"
