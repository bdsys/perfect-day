"""A person's own photo library: several photos at once, and the deleted ones (row 156).

Only photos they own. Those in the "Photos sent to you" box aren't in the library. Another
person's photo answers like one that was never there, and an entry that this person may not
know about is never mentioned: not in a count, and not in what a restore says.

Designs: docs/superpowers/specs/2026-12-29-photo-manager-design.md and, for dates and what a
photo is on, 2026-12-30-photo-manager-step-2-design.md. Functions here do not commit.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta, tzinfo

from fastapi import HTTPException
from pydantic import BaseModel
from sqlalchemy import ColumnElement, and_, delete, exists, false, func, or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Diary, DiaryPermission, Entry, EntryPhoto, Photo, ReceivedPhoto, User
from app.services import storage
from app.services.entry_access import JUST_US, seen_by_member, tagged_in
from app.services.erasing import due, erasing_since
from app.services.photo_limits import photo_room
from app.services.sharing import may_edit_diary
from app.services.tier import limits_for, tier_limit_error

MAX_AT_ONCE = 200
FIRST_DAY = date(1826, 1, 1)  # the year of the first photograph


def in_library(user_id: uuid.UUID) -> ColumnElement[bool]:
    """Theirs, whole, and not in the box. Deleted or not: that is for the query to say."""
    return and_(
        Photo.user_id == user_id,
        Photo.finalized_at.is_not(None),
        ~exists().where(ReceivedPhoto.photo_id == Photo.id).correlate(Photo),
    )


def _in_diary(user_id: uuid.UUID) -> ColumnElement[bool]:
    """For a query with Diary: it is theirs, or shared with them."""
    return or_(
        Diary.owner_user_id == user_id,
        exists()
        .where(DiaryPermission.diary_id == Diary.id, DiaryPermission.user_id == user_id)
        .correlate(Diary),
    )


def _known_to(user_id: uuid.UUID) -> ColumnElement[bool]:
    """For a query with Entry and Diary: a live entry that this person can open."""
    return and_(
        Entry.deleted_at.is_(None),
        Diary.deleted_at.is_(None),
        or_(and_(_in_diary(user_id), seen_by_member(user_id)), tagged_in(user_id)),
    )


async def on_entries(db: AsyncSession, user_id: uuid.UUID) -> dict[uuid.UUID, tuple[int, bool]]:
    """For each of their photos on an entry they can open: on how many, and whether one of
    those is "Just for us"."""
    rows = await db.execute(
        select(EntryPhoto.photo_id, func.count(), func.bool_or(Entry.status == JUST_US))
        .join(Photo, Photo.id == EntryPhoto.photo_id)
        .join(Entry, Entry.id == EntryPhoto.entry_id)
        .join(Diary, Diary.id == Entry.diary_id)
        .where(Photo.user_id == user_id, Photo.deleted_at.is_(None), _known_to(user_id))
        .group_by(EntryPhoto.photo_id)
    )
    return {photo_id: (n, just_us) for photo_id, n, just_us in rows}


async def on_any_entry(db: AsyncSession, user_id: uuid.UUID) -> set[uuid.UUID]:
    """Those of their photos on a live entry, one they can't open too. That only keeps a photo
    out of "Not on an entry", where it would be tidied away out of somebody else's diary."""
    rows = await db.scalars(
        select(EntryPhoto.photo_id)
        .join(Photo, Photo.id == EntryPhoto.photo_id)
        .join(Entry, Entry.id == EntryPhoto.entry_id)
        .join(Diary, Diary.id == Entry.diary_id)
        .where(Photo.user_id == user_id, Entry.deleted_at.is_(None), Diary.deleted_at.is_(None))
        .distinct()
    )
    return set(rows)


async def entries_of(
    db: AsyncSession, user_id: uuid.UUID, photo_id: uuid.UUID
) -> list[tuple[Entry, str | None]]:
    """The entries that a photo of theirs is on and that they can open, newest first, with the
    diary's name: None for somebody who is only tagged, who is never told it (row 148)."""
    live = select(Photo.id).where(
        Photo.id == photo_id, in_library(user_id), Photo.deleted_at.is_(None)
    )
    if await db.scalar(live) is None:
        raise HTTPException(status_code=404, detail="not_found")
    rows = await db.execute(
        select(Entry, Diary.name, _in_diary(user_id))
        .join(EntryPhoto, EntryPhoto.entry_id == Entry.id)
        .join(Diary, Diary.id == Entry.diary_id)
        .where(EntryPhoto.photo_id == photo_id, _known_to(user_id))
        .order_by(Entry.entry_date.desc(), Entry.id)
    )
    return [(entry, name if inside else None) for entry, name, inside in rows]


async def _hold(db: AsyncSession, user_id: uuid.UUID, ids: Collection[uuid.UUID]) -> list[Photo]:
    """Those of *ids* in their library, deleted or not, held until the commit and as they are
    now. In id order, so two requests for the same photos can't wait for each other. The
    nightly erasing takes the same lock, so a photo is restored whole or already gone."""
    return list(
        await db.scalars(
            select(Photo)
            .where(Photo.id.in_(ids), in_library(user_id))
            .order_by(Photo.id)
            .with_for_update(of=Photo)
            .execution_options(populate_existing=True)
        )
    )


async def delete_photos(
    db: AsyncSession, user: User, ids: Collection[uuid.UUID]
) -> Sequence[uuid.UUID]:
    """All of them to the deleted ones, or 404 and none. The entries they were on, whose place
    may have come from them. One deleted already keeps the day it was deleted."""
    photos = await _hold(db, user.id, ids)
    if len(photos) != len(set(ids)):
        raise HTTPException(status_code=404, detail="not_found")
    now = datetime.now(tz=UTC)
    going = [p for p in photos if p.deleted_at is None]
    for photo in going:
        photo.deleted_at = now
    await db.flush()
    return (
        await db.scalars(
            select(EntryPhoto.entry_id)
            .where(EntryPhoto.photo_id.in_([p.id for p in going]))
            .distinct()
        )
    ).all()


async def hold_live(db: AsyncSession, user: User, ids: Collection[uuid.UUID]) -> list[Photo]:
    """404 unless all of *ids* are in their library now; held there until the commit."""
    photos = await _hold(db, user.id, ids)
    if len(photos) != len(set(ids)) or any(p.deleted_at is not None for p in photos):
        raise HTTPException(status_code=404, detail="not_found")
    return photos


async def change_date(
    db: AsyncSession,
    user: User,
    ids: Collection[uuid.UUID],
    day: date,
    at: time | None,
    zone: tzinfo,
) -> None:
    """All of them to *day*, or 404 and none. Without *at*, each keeps its time of day, and one
    that has none gets noon."""
    if not FIRST_DAY <= day <= datetime.now(tz=zone).date() + timedelta(days=1):
        raise HTTPException(
            status_code=422,
            detail={"code": "bad_day", "message": "A photo can't be from that day."},
        )
    for photo in await hold_live(db, user, ids):
        if not photo.date_changed:
            photo.own_taken_at, photo.date_changed = photo.taken_at, True
        clock = at
        if clock is None:
            clock = photo.taken_at.astimezone(zone).time() if photo.taken_at else time(12)
        photo.taken_at = datetime.combine(day, clock, tzinfo=zone).astimezone(UTC)
    await db.flush()


async def own_date(db: AsyncSession, user: User, ids: Collection[uuid.UUID]) -> None:
    """What the photos themselves say again, for those whose date was changed."""
    for photo in await hold_live(db, user, ids):
        if photo.date_changed:
            photo.taken_at, photo.own_taken_at, photo.date_changed = photo.own_taken_at, None, False
    await db.flush()


async def _its_time_is_up(db: AsyncSession) -> ColumnElement[bool]:
    """The nightly erasing takes a photo's files before its row, and may have failed half way:
    from its last day on, a photo is gone, whatever is still there of it."""
    since = await erasing_since(db)
    return due(Photo.deleted_at, datetime.now(tz=UTC), since) if since is not None else false()


async def deleted_photos(db: AsyncSession, user_id: uuid.UUID) -> Sequence[Photo]:
    return (
        await db.scalars(
            select(Photo)
            .where(
                in_library(user_id), Photo.deleted_at.is_not(None), ~await _its_time_is_up(db)
            )
            .order_by(Photo.deleted_at.desc(), Photo.taken_at.desc().nulls_last(), Photo.id)
        )
    ).all()


class RestoredOut(BaseModel):
    restored: int
    already_there: int  # uploaded again since: the copy in the library stays the one
    gone: int  # erased for good
    left_off: int  # restored, but not back on an entry it was on


@dataclass
class _Link:
    entry_id: uuid.UUID
    owner_id: uuid.UUID
    live: bool
    known: bool
    editable: bool


@dataclass
class Restored:
    out: RestoredOut
    # The entries that have a photo back, whose place may come from it.
    entry_ids: set[uuid.UUID] = field(default_factory=set)


async def _photo_links(
    db: AsyncSession, user_id: uuid.UUID, photo_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, list[_Link]]:
    rows = await db.execute(
        select(
            EntryPhoto.photo_id,
            Entry.id,
            Diary.owner_user_id,
            and_(Entry.deleted_at.is_(None), Diary.deleted_at.is_(None)),
            _known_to(user_id),
            may_edit_diary(user_id),
        )
        .join(Entry, Entry.id == EntryPhoto.entry_id)
        .join(Diary, Diary.id == Entry.diary_id)
        .where(EntryPhoto.photo_id.in_(photo_ids))
        .order_by(Entry.id)
    )
    found: dict[uuid.UUID, list[_Link]] = defaultdict(list)
    for photo_id, *link in rows:
        found[photo_id].append(_Link(*link))
    return found


def _same_as(photo: Photo) -> list[tuple[str, object]]:
    """What only one live photo of an account may have (the two unique indexes on photos)."""
    same: list[tuple[str, object]] = []
    if photo.fingerprint is not None:
        same.append(("fingerprint", bytes(photo.fingerprint)))
    if photo.external_id is not None:
        same.append((photo.source, photo.external_id))
    return same


async def _live_copies(
    db: AsyncSession, user_id: uuid.UUID, photos: Sequence[Photo]
) -> set[tuple[str, object]]:
    prints = [p.fingerprint for p in photos if p.fingerprint is not None]
    external = [(p.source, p.external_id) for p in photos if p.external_id is not None]
    live = await db.scalars(
        select(Photo).where(
            Photo.user_id == user_id,
            Photo.deleted_at.is_(None),
            or_(
                Photo.fingerprint.in_(prints),
                tuple_(Photo.source, Photo.external_id).in_(external),
            ),
        )
    )
    return {key for photo in live for key in _same_as(photo)}


async def restore_photos(db: AsyncSession, user: User, ids: Collection[uuid.UUID]) -> Restored:
    """Back into the library, and onto each entry they were on that they can still edit and
    that has room. 403 `tier_limit` and none restored when their own storage has none.

    One whose 30 days are over is gone, even if the nightly job hasn't finished with it. An
    entry in the trash that has room keeps its photo, for when it is restored too. The other
    entries lose the link: a photo must not turn up in a diary its owner has no say in.
    """
    photos = await _hold(db, user.id, ids)
    over = set(
        await db.scalars(
            select(Photo.id).where(Photo.id.in_([p.id for p in photos]), await _its_time_is_up(db))
        )
    )
    photos = [p for p in photos if p.id not in over]
    out = RestoredOut(restored=0, already_there=0, gone=len(set(ids)) - len(photos), left_off=0)
    done = Restored(out)
    # Restored in another tab just now: what was asked for is so.
    out.restored = sum(p.deleted_at is None for p in photos)
    when = {p.id: p.deleted_at for p in photos if p.deleted_at is not None}
    waiting = sorted((p for p in photos if p.id in when), key=lambda p: when[p.id], reverse=True)
    if not waiting:
        return done
    links = await _photo_links(db, user.id, [p.id for p in waiting])

    # An entry's lock before an account's (services/storage.py), each kind in id order.
    entry_ids = {link.entry_id for of in links.values() for link in of}
    await db.execute(
        select(Entry.id)
        .where(Entry.id.in_(entry_ids))
        .order_by(Entry.id)
        .with_for_update(key_share=True)
    )
    payer_ids = {user.id} | {link.owner_id for of in links.values() for link in of}
    payers = {
        payer.id: payer
        for payer in await db.scalars(
            select(User)
            .where(User.id.in_(payer_ids))
            .order_by(User.id)
            .with_for_update(key_share=True, of=User)
        )
    }
    links = await _photo_links(db, user.id, [p.id for p in waiting])  # as they are now
    taken = await _live_copies(db, user.id, waiting)
    used_before, _ = await storage.in_use(db, user.id)
    room: dict[uuid.UUID, int | None] = {}
    space: dict[uuid.UUID, int] = {}

    for photo in waiting:
        same = _same_as(photo)
        if any(key in taken for key in same):
            out.already_there += 1
            continue
        taken.update(same)
        off: list[uuid.UUID] = []
        on_diaries_of: set[uuid.UUID] = set()
        size = photo.bytes or 0
        missed = False
        for link in links.get(photo.id, []):
            owner = payers.get(link.owner_id)
            if owner is None or not link.editable:
                off.append(link.entry_id)
                missed = missed or link.known
                continue
            if link.entry_id not in room:
                room[link.entry_id] = await photo_room(db, link.entry_id, owner, lock=False)
            if owner.id != user.id and owner.id not in space:
                limit = limits_for(owner.subscription_tier).storage_bytes
                space[owner.id] = limit - (await storage.in_use(db, owner.id))[0]
            left = room[link.entry_id]
            # What is on an entry in the trash counts toward nobody but its uploader.
            pays = link.live and owner.id != user.id and owner.id not in on_diaries_of
            if left == 0 or (pays and size > space[owner.id]):
                off.append(link.entry_id)
                missed = True
                continue
            if left is not None:
                room[link.entry_id] = left - 1
            if pays:
                space[owner.id] -= size
                on_diaries_of.add(owner.id)
            if link.live:
                done.entry_ids.add(link.entry_id)
        if off:
            await db.execute(
                delete(EntryPhoto).where(
                    EntryPhoto.photo_id == photo.id, EntryPhoto.entry_id.in_(off)
                )
            )
        photo.deleted_at = None
        out.restored += 1
        out.left_off += missed
    await db.flush()

    limit = limits_for(payers[user.id].subscription_tier).storage_bytes
    used, _ = await storage.in_use(db, user.id)
    if used > limit and used > used_before:
        raise tier_limit_error(source="storage", limit=limit, current=used_before, needed=used)
    return done
