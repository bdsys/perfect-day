"""The diaries and photos in "Download my data", divided over files that aren't too large (row 159).

A download that breaks off starts over, so no file is much over PART_BYTES. A diary that fits
is one file; a larger one has a file for each year, and a year that is still too large is cut
between days. The first file is open at the start and the last at the end, and each begins
where the one before stops, so whatever is added meanwhile is in one of them.
"""

from __future__ import annotations

import re
import uuid
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, date, datetime, time, tzinfo
from itertools import groupby
from typing import Literal

from pydantic import BaseModel
from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.core.photo_crypto import PURPOSE_DISPLAY
from app.models import Diary, Entry, EntryPhoto, Photo, User
from app.services.export import page_to_read
from app.services.export.contents import (
    READABLE,
    entries_in,
    entries_of,
    export_zone,
    first_days,
    is_clean_copy,
    other_photos,
    owned,
    photo_name,
)
from app.services.zip_stream import PhotoFile, SmallFile

PART_BYTES = 500_000_000
OTHER = "Your other photos"
# About what the JPEG of ours beside a HEIC photo takes; its size isn't kept anywhere.
LOOK_BYTES = 1_000_000


class Part(BaseModel):
    kind: Literal["data", "diary", "photos"]
    diary_id: uuid.UUID | None = None
    first: date | None = None  # in it; None: from the beginning
    until: date | None = None  # not in it; None: to the end


class FileOut(BaseModel):
    name: str
    bytes: int  # noqa: A003  # about: the zip itself adds a little
    part: Part


class DiaryFiles(BaseModel):
    id: uuid.UUID
    name: str
    entries: int
    photos: int
    files: list[FileOut]


class OtherFiles(BaseModel):
    photos: int
    files: list[FileOut]


class Overview(BaseModel):
    diaries: list[DiaryFiles]
    other: OtherFiles


def safe_name(name: str) -> str:
    """As a file name on any computer."""
    plain = re.sub(r'[\x00-\x1f\x7f/\\:*?"<>|]+', " ", name)
    return " ".join(plain.split())[:80].strip(". ") or "Diary"


def split(
    days: Sequence[tuple[date, int]], limit: int | None = None
) -> list[tuple[str, date | None, date | None, int]]:
    """*days* in order, each with its bytes: (label, first, until, bytes) for each file."""
    limit = limit or PART_BYTES
    if not days:
        return []
    total = sum(size for _, size in days)
    if total <= limit:
        return [("", None, None, total)]
    cut: list[tuple[str, date, int]] = []
    for year, in_year in groupby(days, key=lambda d: d[0].year):
        parts: list[tuple[date, int]] = []
        for day, size in in_year:
            if parts and parts[-1][1] + size <= limit:
                parts[-1] = (parts[-1][0], parts[-1][1] + size)
            else:
                parts.append((day if parts else date(year, 1, 1), size))
        several = len(parts) > 1
        cut += [
            (f"{year}, part {n}" if several else f"{year}", first, size)
            for n, (first, size) in enumerate(parts, 1)
        ]
    ends = [first for _, first, _ in cut[1:]] + [None]
    return [
        (label, first if n else None, until, size)
        for n, ((label, first, size), until) in enumerate(zip(cut, ends, strict=True))
    ]


def _files(name: str, part: Part, days: dict[date, int]) -> list[FileOut]:
    return [
        FileOut(
            name=f"{name} {label}".rstrip() + ".zip",
            bytes=size,
            part=part.model_copy(update={"first": first, "until": until}),
        )
        for label, first, until, size in split(sorted(days.items()))
    ]


def _day(photo_at: datetime | None, added: datetime, zone: tzinfo) -> date:
    """One without a date goes by the day it was added."""
    return (photo_at or added).astimezone(zone).date()


async def overview(db: AsyncSession, user: User, drafts: bool) -> Overview:
    mine = (await db.scalars(select(Diary).where(owned(user.id)).order_by(Diary.created_at))).all()
    counts = {
        diary_id: n
        for diary_id, n in await db.execute(
            select(Entry.diary_id, func.count())
            .where(Entry.diary_id.in_([d.id for d in mine]), entries_in(drafts))
            .group_by(Entry.diary_id)
        )
    }
    days: dict[uuid.UUID, dict[date, int]] = defaultdict(lambda: defaultdict(int))
    photos: dict[uuid.UUID, set[uuid.UUID]] = defaultdict(set)
    with_a_look = and_(
        Photo.user_id == user.id,
        Photo.mime_type.in_(("image/heic", "image/heif")),
        Photo.display_s3_key.is_not(None),
    )
    for diary_id, day, photo_id, size, look in await db.execute(
        select(Entry.diary_id, Entry.entry_date, Photo.id, Photo.bytes, with_a_look)
        .join(EntryPhoto, EntryPhoto.entry_id == Entry.id)
        .join(Photo, Photo.id == EntryPhoto.photo_id)
        .where(Entry.diary_id.in_([d.id for d in mine]), entries_in(drafts), READABLE)
        .distinct()
    ):
        photos[diary_id].add(photo_id)
        days[diary_id][day] += (size or 0) + (LOOK_BYTES if look else 0)
    # Also a day without photos: its entry is on the page to read.
    for diary_id, day in await db.execute(
        select(Entry.diary_id, Entry.entry_date)
        .where(Entry.diary_id.in_([d.id for d in mine]), entries_in(drafts))
        .distinct()
    ):
        days[diary_id][day] += 0
    zone = await export_zone(db, user.id)
    loose: dict[date, int] = defaultdict(int)
    n = 0
    for at, added, size in await db.execute(
        select(Photo.taken_at, Photo.created_at, Photo.bytes).where(other_photos(user.id, drafts))
    ):
        n += 1
        loose[_day(at, added, zone)] += size or 0
    return Overview(
        diaries=[
            DiaryFiles(
                id=d.id,
                name=d.name,
                entries=counts.get(d.id, 0),
                photos=len(photos[d.id]),
                files=_files(safe_name(d.name), Part(kind="diary", diary_id=d.id), days[d.id]),
            )
            for d in mine
        ],
        other=OtherFiles(photos=n, files=_files(OTHER, Part(kind="photos"), loose)),
    )


async def name_of(db: AsyncSession, user: User, part: Part, drafts: bool) -> str | None:
    """What the file is called. None if there is no such file: not their diary, or nothing in it."""
    found = await overview(db, user, drafts)
    if part.kind == "photos":
        name, there = OTHER, found.other.files
    else:
        diary = next((d for d in found.diaries if d.id == part.diary_id), None)
        name, there = (safe_name(diary.name), diary.files) if diary else ("", [])
    if not there:
        return None
    # Divided otherwise since the page was opened: the days are still those they asked for.
    label = f" from {part.first}" if part.first else ""
    return next((f.name for f in there if f.part == part), f"{name}{label}.zip")


def _in(part: Part, day: date) -> bool:
    return (part.first is None or part.first <= day) and (part.until is None or day < part.until)


async def _photos(
    db: AsyncSession, user: User, part: Part, drafts: bool
) -> list[tuple[Photo, PhotoFile]]:
    """The photos of one file, each once. None from a diary that isn't theirs."""
    zone = await export_zone(db, user.id)
    if part.kind == "diary":
        rows = await db.execute(
            select(Photo, Entry.entry_date)
            .join(EntryPhoto, EntryPhoto.photo_id == Photo.id)
            .join(Entry, Entry.id == EntryPhoto.entry_id)
            .join(Diary, Diary.id == Entry.diary_id)
            .where(Diary.id == part.diary_id, owned(user.id), entries_in(drafts), READABLE)
        )
        photos = {p.id: p for p, day in rows if _in(part, day)}
    elif part.kind == "photos":
        found = await db.scalars(select(Photo).where(other_photos(user.id, drafts)))
        photos = {p.id: p for p in found if _in(part, _day(p.taken_at, p.created_at, zone))}
    else:
        photos = {}
    days = await first_days(
        db, user.id, [p.id for p in photos.values() if is_clean_copy(p, user.id)]
    )

    def one(p: Photo) -> PhotoFile:
        clean = is_clean_copy(p, user.id)
        day = days.get(p.id)
        if clean:
            at = datetime.combine(day, time(), UTC) if day else None
        else:
            at = p.taken_at.astimezone(zone) if p.taken_at else None
        assert p.dek_ciphertext is not None  # READABLE
        return PhotoFile(
            name="photos/" + photo_name(p, user.id, zone, day),
            at=at,
            key=p.s3_key,
            wrapped_dek=p.dek_ciphertext,
            user_id=p.user_id,
            clean=clean,
            mime=p.mime_type,
        )

    return sorted(((p, one(p)) for p in photos.values()), key=lambda both: both[1].name)


async def photo_files(db: AsyncSession, user: User, part: Part, drafts: bool) -> list[PhotoFile]:
    return [file for _, file in await _photos(db, user, part, drafts)]


def _to_look_at(photo: Photo, file: PhotoFile) -> PhotoFile | None:
    """Few browsers show a HEIC photo: the JPEG we keep of it. Of somebody else's the clean
    copy is a JPEG already."""
    if not file.name.endswith((".heic", ".heif")) or photo.display_s3_key is None:
        return None
    name = file.name.rsplit(".", 1)[0] + " (to look at).jpg"
    return replace(
        file, name=name, key=photo.display_s3_key, mime="image/jpeg", purpose=PURPOSE_DISPLAY
    )


async def whole_file(
    db: AsyncSession, user: User, part: Part, drafts: bool
) -> list[SmallFile | PhotoFile]:
    """What goes in one zip: a diary's has the page to read first. Empty if there is no such
    diary of theirs."""
    photos = await _photos(db, user, part, drafts)
    if part.kind != "diary":
        return [file for _, file in photos]
    diary = await db.scalar(select(Diary).where(Diary.id == part.diary_id, owned(user.id)))
    if diary is None:
        return []
    files: list[PhotoFile] = []
    shown: dict[uuid.UUID, str] = {}
    for photo, file in photos:
        copy = _to_look_at(photo, file)
        files += [file, copy] if copy else [file]
        shown[photo.id] = (copy or file).name
    entries = await entries_of(db, diary.id, drafts, part.first, part.until)
    page = await run_in_threadpool(
        page_to_read.write,
        name=diary.name,
        time_zone=diary.timezone,
        entries=entries,
        shown=shown,
        unit=user.temperature_unit,
        whole=part.first is None and part.until is None,
    )
    return [page, *files]
