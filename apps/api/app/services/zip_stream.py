"""A zip file that is made while it is sent: one photo at a time in memory, never on disk, and
no database connection held meanwhile (row 156, step two; shared with row 159).

One download at a time for each person, whatever it is of. A large kind of download can also
take one of a few places that everybody shares.
"""

from __future__ import annotations

import asyncio
import secrets
import struct
import time
import uuid
from collections.abc import AsyncIterator, Callable, Iterator, Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile, ZipInfo

import anyio
from botocore.exceptions import ClientError
from cryptography.exceptions import InvalidTag
from redis.exceptions import RedisError
from starlette.concurrency import run_in_threadpool

from app.core.dependencies import get_redis
from app.core.photo_crypto import PURPOSE_FULL, unwrap_dek
from app.services.photos import make_save_copy, read_object

# A download that stopped without a word gives its turn back after this long.
TURN_SECONDS = 60
# One of the places for everybody is given up after this, though the download goes on: a slow
# or paused one costs the server little, and nobody can keep the others waiting with it.
SHARED_SECONDS = 600
PIECE = 256 * 1024
LEFT_OUT = "Photos left out.txt"
ENDING = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "image/gif": "gif",
    "image/avif": "avif",
    "image/heic": "heic",
    "image/heif": "heif",
}


@dataclass(frozen=True)
class Turn:
    token: str
    keys: tuple[str, ...]


def _turn_key(user_id: uuid.UUID) -> str:
    return f"download:turn:{user_id}"


def _shared_keys(places: int) -> list[str]:
    return [f"download:shared:{n}" for n in range(places)]


async def is_running(user_id: uuid.UUID) -> bool:
    return bool(await get_redis().exists(_turn_key(user_id)))


async def all_busy(places: int) -> bool:
    return int(await get_redis().exists(*_shared_keys(places))) >= places


async def take_turn(user_id: uuid.UUID, *, shared: int | None = None) -> Turn | None:
    """None while this person has another download running, or while all of the *shared*
    places are taken."""
    token, own = secrets.token_hex(8), _turn_key(user_id)
    if not await get_redis().set(own, token, nx=True, ex=TURN_SECONDS):
        return None
    if shared is None:
        return Turn(token, (own,))
    for key in _shared_keys(shared):
        if await get_redis().set(key, token, nx=True, ex=TURN_SECONDS):
            return Turn(token, (own, key))
    await end_turn(Turn(token, (own,)))
    return None


async def end_turn(turn: Turn) -> None:
    for key in turn.keys:
        if await get_redis().get(key) == turn.token:
            await get_redis().delete(key)


async def _keep_turn(turn: Turn) -> None:
    """For as long as the download is open, also while the browser takes nothing."""
    own, *shared = turn.keys
    began = time.monotonic()
    while True:
        await asyncio.sleep(TURN_SECONDS / 3)
        if time.monotonic() - began > SHARED_SECONDS:
            shared = []  # it runs out by itself
        with suppress(RedisError):
            for key in (own, *shared):
                if await get_redis().get(key) == turn.token:
                    await get_redis().expire(key, TURN_SECONDS)


@dataclass(frozen=True)
class SmallFile:
    name: str
    data: bytes


@dataclass(frozen=True)
class PhotoFile:
    name: str
    at: datetime | None  # where the person is
    key: str
    wrapped_dek: bytes
    user_id: uuid.UUID  # whose photo it is
    clean: bool = False  # somebody else's: without place, camera or time, as Save gives it
    mime: str | None = None
    purpose: bytes = PURPOSE_FULL  # which of the photo's stored copies *key* is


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


def _photo(file: PhotoFile) -> bytes | None:
    """None if this one can't be read. A store that doesn't answer is something else: then
    nothing can, and the download breaks off instead of looking whole."""
    try:
        data = read_object(file.key, unwrap_dek(file.wrapped_dek, file.user_id), file.purpose)
        return make_save_copy(data, file.mime or "image/jpeg")[0] if file.clean else data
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


def _add(z: ZipFile, name: str, at: datetime | None, data: bytes, *, shrink: bool) -> None:
    about = _about(name, at)
    about.compress_type = ZIP_DEFLATED if shrink else ZIP_STORED  # photos are already
    z.writestr(about, data)


async def zip_parts(
    turn: Turn,
    files: Sequence[SmallFile | PhotoFile],
    done: Callable[[int], None] | None = None,
) -> AsyncIterator[bytes]:
    """The zip file, piece by piece. *done* is told its size, once all of it was sent."""
    pipe, left_out = _Pipe(), []
    keeping = asyncio.create_task(_keep_turn(turn))
    try:
        with ZipFile(pipe, "w") as z:  # type: ignore[call-overload]  # all that it uses
            for file in files:
                if isinstance(file, SmallFile):
                    now = datetime.now()
                    await run_in_threadpool(_add, z, file.name, now, file.data, shrink=True)
                else:
                    data = await run_in_threadpool(_photo, file)
                    if data is None:
                        left_out.append(file.name)
                        continue
                    await run_in_threadpool(_add, z, file.name, file.at, data, shrink=False)
                    del data
                for piece in pipe.take():
                    yield piece
            if left_out:
                said = "These photos couldn't be read, so they aren't in this file:"
                z.writestr(LEFT_OUT, "\r\n".join([said, *left_out, ""]))
        for piece in pipe.take():
            yield piece
        if done is not None:
            done(pipe.size)
    finally:
        keeping.cancel()
        # Also when the browser gave up, which cancels whatever is awaited here.
        with anyio.CancelScope(shield=True):
            await end_turn(turn)
