"""Several of a person's own photos in one zip file: the originals, as they were uploaded,
with the date and place the camera wrote in them (row 156, step two; Andrew, 2026-12-30).

A browser fetches a file of its own accord, without our sign-in. So signed in it gets a
ticket, which it sends in a form, never in an address: those are logged. A ticket works once,
for five minutes. The photos are decrypted and sent one at a time, never on disk, and no
database connection is held meanwhile.

Design: docs/superpowers/specs/2026-12-30-photo-manager-step-2-design.md § Downloading.
"""

from __future__ import annotations

import asyncio
import hashlib
import secrets
import struct
import uuid
from collections.abc import AsyncIterator, Iterator, Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, tzinfo
from zipfile import ZipFile, ZipInfo

import anyio
from botocore.exceptions import ClientError
from cryptography.exceptions import InvalidTag
from pydantic import BaseModel
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.core.dependencies import get_redis
from app.core.photo_crypto import PURPOSE_FULL, unwrap_dek
from app.models import Photo, User
from app.services.photo_library import in_library
from app.services.photos import read_object

TICKET_SECONDS = 300
# A download that stopped without a word gives its turn back after this long.
TURN_SECONDS = 60
PIECE = 256 * 1024
LEFT_OUT = "Photos left out.txt"
_ENDING = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "image/gif": "gif",
    "image/avif": "avif",
    "image/heic": "heic",
    "image/heif": "heif",
}


def _ticket_key(ticket: str) -> str:
    return f"photo-download:ticket:{hashlib.sha256(ticket.encode()).hexdigest()}"


def _turn_key(user_id: uuid.UUID) -> str:
    return f"photo-download:turn:{user_id}"


class Ticket(BaseModel):
    user_id: uuid.UUID
    session_version: int  # as in an access token: signing out everywhere ends it
    photo_ids: list[uuid.UUID]
    zone: str  # to name the photos in


async def make_ticket(user: User, ids: Sequence[uuid.UUID], zone: str) -> str:
    ticket = secrets.token_urlsafe(32)
    what = Ticket(
        user_id=user.id, session_version=user.session_version, photo_ids=list(ids), zone=zone
    )
    await get_redis().set(_ticket_key(ticket), what.model_dump_json(), ex=TICKET_SECONDS)
    return ticket


async def use_ticket(db: AsyncSession, ticket: str) -> Ticket | None:
    """None the second time, and once they signed out everywhere or closed the account."""
    found = await get_redis().getdel(_ticket_key(ticket))
    if found is None:
        return None
    what = Ticket.model_validate_json(found)
    user = await db.get(User, what.user_id)
    if user is None or user.deleted_at or user.session_version != what.session_version:
        return None
    return what


async def is_running(user_id: uuid.UUID) -> bool:
    return bool(await get_redis().exists(_turn_key(user_id)))


async def take_turn(user_id: uuid.UUID) -> str | None:
    """One download at a time for each person: None while another is running."""
    turn = secrets.token_hex(8)
    taken = await get_redis().set(_turn_key(user_id), turn, nx=True, ex=TURN_SECONDS)
    return turn if taken else None


async def _end_turn(user_id: uuid.UUID, turn: str) -> None:
    if await get_redis().get(_turn_key(user_id)) == turn:
        await get_redis().delete(_turn_key(user_id))


async def _keep_turn(user_id: uuid.UUID, turn: str) -> None:
    """For as long as the download is open, also while the browser takes nothing."""
    while True:
        await asyncio.sleep(TURN_SECONDS / 3)
        with suppress(RedisError):
            if await get_redis().get(_turn_key(user_id)) == turn:
                await get_redis().expire(_turn_key(user_id), TURN_SECONDS)


@dataclass(frozen=True)
class PhotoFile:
    name: str
    at: datetime | None  # where the person is
    key: str
    wrapped_dek: bytes
    user_id: uuid.UUID


async def files_of(
    db: AsyncSession, user_id: uuid.UUID, ids: Sequence[uuid.UUID], zone: tzinfo
) -> list[PhotoFile]:
    """Those that are still in their library, oldest first."""
    photos = await db.scalars(
        select(Photo)
        .where(
            Photo.id.in_(ids),
            in_library(user_id),
            Photo.deleted_at.is_(None),
            Photo.dek_ciphertext.is_not(None),
        )
        .order_by(Photo.taken_at.nulls_last(), Photo.created_at, Photo.id)
    )
    files: list[PhotoFile] = []
    taken: set[str] = set()
    for photo in photos:
        assert photo.dek_ciphertext is not None
        at = photo.taken_at.astimezone(zone) if photo.taken_at else None
        stem = f"{at:%Y-%m-%d %H.%M.%S}" if at else "No date"
        ending = _ENDING.get(photo.mime_type or "", "jpg")
        name, n = f"{stem}.{ending}", 1
        while name in taken:
            n += 1
            name = f"{stem} ({n}).{ending}"
        taken.add(name)
        files.append(PhotoFile(name, at, photo.s3_key, photo.dek_ciphertext, user_id))
    return files


class _Pipe:
    """What ZipFile writes, to be taken out and sent as it goes. It can go back to what isn't
    taken yet, which is how a photo's size gets in front of it."""

    def __init__(self) -> None:
        self.parts: list[bytes] = []
        self.sent = 0  # where the first part starts
        self.size = 0
        self.at = 0

    def write(self, data: bytes) -> int:
        if self.at == self.size:
            self.parts.append(data)
            self.size += len(data)
        else:
            start = self.sent
            for n, part in enumerate(self.parts):
                if start == self.at and len(part) == len(data):
                    self.parts[n] = data
                    break
                start += len(part)
            else:
                raise ValueError("only a whole part can be written again")
        self.at += len(data)
        return len(data)

    def tell(self) -> int:
        return self.at

    def seek(self, to: int) -> int:
        self.at = to
        return to

    def flush(self) -> None:
        pass

    def take(self) -> Iterator[bytes]:
        parts, self.parts, self.sent = self.parts, [], self.size
        for part in parts:
            for i in range(0, len(part), PIECE):
                yield part[i : i + PIECE]


def _original(file: PhotoFile) -> bytes | None:
    """None if this one can't be read. A store that doesn't answer is something else: then
    nothing can, and the download breaks off instead of looking whole."""
    try:
        return read_object(file.key, unwrap_dek(file.wrapped_dek, file.user_id), PURPOSE_FULL)
    except (ValueError, InvalidTag, struct.error):
        return None
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") in ("NoSuchKey", "404"):
            return None
        raise


def _about(name: str, at: datetime | None) -> ZipInfo:
    # A zip knows no year before 1980 and none after 2107.
    when = at.timetuple()[:6] if at and 1980 <= at.year <= 2107 else (1980, 1, 1, 0, 0, 0)
    return ZipInfo(name, when)


async def zip_parts(
    user_id: uuid.UUID, turn: str, files: Sequence[PhotoFile]
) -> AsyncIterator[bytes]:
    """The zip file, piece by piece, with one photo at a time in memory. Not compressed:
    photos are already."""
    pipe, left_out = _Pipe(), []
    keeping = asyncio.create_task(_keep_turn(user_id, turn))
    try:
        with ZipFile(pipe, "w") as z:  # type: ignore[call-overload]  # all that it uses
            for file in files:
                data = await run_in_threadpool(_original, file)
                if data is None:
                    left_out.append(file.name)
                    continue
                await run_in_threadpool(z.writestr, _about(file.name, file.at), data)
                del data
                for piece in pipe.take():
                    yield piece
            if left_out:
                said = "These photos couldn't be read, so they aren't in this file:"
                z.writestr(LEFT_OUT, "\r\n".join([said, *left_out, ""]))
        for piece in pipe.take():
            yield piece
    finally:
        keeping.cancel()
        # Also when the browser gave up, which cancels whatever is awaited here.
        with anyio.CancelScope(shield=True):
            await _end_turn(user_id, turn)
