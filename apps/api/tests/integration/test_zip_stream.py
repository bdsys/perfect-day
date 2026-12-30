"""What every download shares: the zip that is made while it is sent, whose turn it is, and the
ticket a browser fetches it with (rows 156 and 159)."""

from __future__ import annotations

import asyncio
import io
import uuid
import zipfile
from datetime import UTC, datetime, timedelta

import pytest
from PIL import Image
from pydantic import BaseModel
from sqlalchemy import select

from app.models import Photo
from app.services import download_ticket as tickets
from app.services import zip_stream as zs
from tests.fixtures.factories import make_user
from tests.integration.photo_helpers import gps_heic_bytes, jpeg_with_exif, upload_photo
from tests.integration.talk_helpers import auth

pytestmark = pytest.mark.usefixtures("photos_bucket")


class Pears(BaseModel):
    kind: str = "pears"
    n: int


class Apples(BaseModel):
    n: int


async def _file(client, db, who, body: bytes, mime="image/jpeg", clean=False) -> zs.PhotoFile:
    pid = await upload_photo(client, auth(who), body, mime)
    photo = await db.scalar(select(Photo).where(Photo.id == uuid.UUID(pid)))
    return zs.PhotoFile(
        "a.jpg", None, photo.s3_key, photo.dek_ciphertext, who.id, clean=clean, mime=mime
    )


async def _zip(who, files, **kw) -> zipfile.ZipFile:
    turn = await zs.take_turn(who.id)
    assert turn is not None
    z = zipfile.ZipFile(io.BytesIO(b"".join([p async for p in zs.zip_parts(turn, files, **kw)])))
    assert z.testzip() is None
    return z


async def test_words_and_photos_in_one_file(client, db_session):
    sam = await make_user(db_session)
    body = jpeg_with_exif()
    words = "Zoë’s day\n" * 50_000  # longer than one piece
    sent = []
    z = await _zip(
        sam,
        [zs.SmallFile("data.json", words.encode()), await _file(client, db_session, sam, body)],
        done=sent.append,
    )
    assert z.namelist() == ["data.json", "a.jpg"]
    assert z.read("data.json").decode() == words
    assert z.read("a.jpg") == body
    # Words shrink, photos don't.
    assert [i.compress_type for i in z.infolist()] == [zipfile.ZIP_DEFLATED, zipfile.ZIP_STORED]
    assert len(sent) == 1 and sent[0] > len(body)


@pytest.mark.parametrize("mime", ["image/jpeg", "image/heic"])
async def test_a_clean_copy_says_nothing_about_when_and_where(client, db_session, mime):
    sam = await make_user(db_session)
    body = jpeg_with_exif() if mime == "image/jpeg" else gps_heic_bytes()
    z = await _zip(
        sam, [await _file(client, db_session, sam, body, mime, clean=True)]
    )
    im = Image.open(io.BytesIO(z.read("a.jpg")))
    assert im.format == "JPEG"
    exif = im.getexif()
    assert not exif.get_ifd(0x8825) and not exif.get_ifd(0x8769).get(0x9003)
    assert 0x010F not in exif  # the camera


async def test_a_file_that_breaks_off_isnt_counted(client, db_session):
    sam = await make_user(db_session)
    sent: list[int] = []
    turn = await zs.take_turn(sam.id)
    parts = zs.zip_parts(turn, [zs.SmallFile("a.txt", b"a" * 10)], sent.append)
    await anext(parts)
    await parts.aclose()
    assert sent == [] and not await zs.is_running(sam.id)


async def test_only_so_many_at_once_for_everybody():
    one, two, three = (uuid.uuid4() for _ in range(3))
    first = await zs.take_turn(one, shared=2)
    assert first and not await zs.all_busy(2)
    second = await zs.take_turn(two, shared=2)
    assert second
    assert await zs.all_busy(2)
    assert await zs.take_turn(three, shared=2) is None
    assert not await zs.is_running(three)  # so they can still download photos
    assert await zs.take_turn(three)
    await zs.end_turn(first)
    assert not await zs.all_busy(2)
    await zs.end_turn(second)  # the places are the same for the next test


async def test_a_ticket_is_for_one_thing(db_session):
    sam = await make_user(db_session)
    ticket = await tickets.make(sam, Pears(n=3))
    assert await tickets.use(db_session, ticket, Apples) is None
    ticket = await tickets.make(sam, Pears(n=3))
    user, what = await tickets.use(db_session, ticket, Pears)
    assert (user.id, what) == (sam.id, Pears(n=3))
    assert await tickets.use(db_session, ticket, Pears) is None


async def test_who_is_closing_their_account(db_session):
    sam = await make_user(db_session)
    now = datetime.now(UTC)
    sam.deleted_at, sam.hard_delete_after = now, now + timedelta(days=7)
    await db_session.commit()
    ticket = await tickets.make(sam, Pears(n=1))
    assert await tickets.use(db_session, ticket, Pears) is None
    ticket = await tickets.make(sam, Pears(n=1))
    assert await tickets.use(db_session, ticket, Pears, closing=True) is not None
    ticket = await tickets.make(sam, Pears(n=1))
    sam.hard_delete_after = now - timedelta(minutes=1)
    await db_session.commit()
    assert await tickets.use(db_session, ticket, Pears, closing=True) is None


async def test_a_paused_download_does_not_keep_everybody_waiting(monkeypatch):
    monkeypatch.setattr(zs, "TURN_SECONDS", 1)
    monkeypatch.setattr(zs, "SHARED_SECONDS", 1)
    who = uuid.uuid4()
    turn = await zs.take_turn(who, shared=1)
    parts = zs.zip_parts(turn, [zs.SmallFile("a.txt", b"a"), zs.SmallFile("b.txt", b"b")])
    await anext(parts)
    assert await zs.all_busy(1)
    await asyncio.sleep(3)
    assert not await zs.all_busy(1)
    assert await zs.is_running(who)  # their own turn lasts as long as the download
    assert [p async for p in parts]  # and it goes on
    assert not await zs.is_running(who)
