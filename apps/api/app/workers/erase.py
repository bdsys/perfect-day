"""Erase for good what was deleted 30 days ago: photos, and entries in the trash.

A family's data goes here and does not come back, so each item is its own transaction:
lock its row, look again whether it is still deleted and due, erase, commit. A restore
that lands first wins.

A photo's files go before its row. Storage has no rollback: if this stops half-way the row
is still there, deleted and due, and the next run deletes the files again (harmless) and
then the row. The other way round could leave files that nothing points to.

What decides that something is due, and what is remembered of an erased entry:
services/erasing.py.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import structlog
from sqlalchemy import ColumnElement, and_, delete, func, select, true

from app.models import Entry, Event, Photo, RuleSeriesClaim
from app.services import erasing
from app.workers.utils import db_session

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

log = structlog.get_logger()

# At most this many entries, and this many photos, in one night; the rest wait for the next.
RUN_LIMIT = 500
# Storage or the database is down: stop, and don't hold the hard-delete lock for hours.
STOP_AFTER_FAILURES = 10


@dataclass
class Counts:
    due: int = 0  # when the run started; more than RUN_LIMIT are left for the next nights
    erased: int = 0
    skipped: int = 0  # restored or changed since the list was made
    failed: int = 0
    held: int = 0  # old enough, but kept: see erasing.entry_may_go and photo_may_go
    waiting: int = 0  # deleted, not old enough yet


@dataclass
class Report:
    entries: Counts
    photos: Counts


async def erase_deleted(
    *, now: datetime | None = None, limit: int = RUN_LIMIT, dry_run: bool = False
) -> Report:
    """One run. With *dry_run* it only counts; *now* may then lie ahead, to look forward."""
    from app.workers.hard_delete import hard_delete_lock

    now = now or datetime.now(tz=UTC)
    if dry_run:
        async with db_session() as db:
            since = await erasing.erasing_since(db) or now
            return await _look(db, now, since)

    # An account's or diary's deletion moves and erases the same rows: one at a time.
    async with hard_delete_lock(wait=True):
        async with db_session() as db:
            since = await erasing.start_clock(db, now)
            report = await _look(db, now, since)
            entry_ids = await _due_ids(db, Entry, erasing.entry_may_go(), now, since, limit)
            photo_ids = await _due_ids(db, Photo, erasing.photo_may_go(), now, since, limit)
        await _each(entry_ids, lambda i: _erase_entry(i, now, since), report.entries, "entry")
        await _each(photo_ids, lambda i: _erase_photo(i, now, since), report.photos, "photo")
    # Counts only: never an id, a title or a key.
    log.info("erase_deleted", entries=asdict(report.entries), photos=asdict(report.photos))
    return report


async def erase_named(
    entry_ids: list[uuid.UUID], photo_ids: list[uuid.UUID], *, now: datetime | None = None
) -> Report:
    """Erase these again after a restore brought them back (row 67): they were erased for good
    once, so neither the 30 days nor `erasing_since` is waited for. They must be marked
    deleted, which services/deletion_replay.py has done.
    """
    from app.workers.hard_delete import hard_delete_lock

    now = now or datetime.now(tz=UTC)
    long_ago = now - 2 * erasing.ERASE_AFTER
    report = Report(entries=Counts(due=len(entry_ids)), photos=Counts(due=len(photo_ids)))
    async with hard_delete_lock(wait=True):
        await _each(
            entry_ids,
            lambda i: _erase_entry(i, now, long_ago, whole_diary_waits=False),
            report.entries,
            "entry",
        )
        await _each(photo_ids, lambda i: _erase_photo(i, now, long_ago), report.photos, "photo")
    log.info("erase_named", entries=asdict(report.entries), photos=asdict(report.photos))
    return report


async def _look(db: AsyncSession, now: datetime, since: datetime) -> Report:
    async def counts(model: type[Entry] | type[Photo], may_go: ColumnElement[bool]) -> Counts:
        old_enough = erasing.due(model.deleted_at, now, since)
        total, old, go = (
            await db.execute(
                select(
                    func.count(),
                    func.count().filter(old_enough),
                    func.count().filter(and_(old_enough, may_go)),
                ).where(model.deleted_at.is_not(None))
            )
        ).one()
        return Counts(due=go, held=old - go, waiting=total - old)

    return Report(
        entries=await counts(Entry, erasing.entry_may_go()),
        photos=await counts(Photo, erasing.photo_may_go()),
    )


async def _due_ids(
    db: AsyncSession,
    model: type[Entry] | type[Photo],
    may_go: ColumnElement[bool],
    now: datetime,
    since: datetime,
    limit: int,
) -> list[uuid.UUID]:
    rows = await db.scalars(
        select(model.id)
        .where(erasing.due(model.deleted_at, now, since), may_go)
        # In no order, so a few items that fail every night can't keep the rest from their turn.
        .order_by(func.random())
        .limit(limit)
    )
    return list(rows)


async def _each(
    ids: list[uuid.UUID],
    erase: Callable[[uuid.UUID], Awaitable[bool]],
    counts: Counts,
    kind: str,
) -> None:
    from app.workers.beat_tasks import _failure_site

    in_a_row = 0
    for item_id in ids:
        try:
            erased = await erase(item_id)
        except Exception as e:
            # Type and place only: an error's text can hold a key or a row's values.
            log.warning(
                "erase_deleted_failed", kind=kind, error=type(e).__name__, where=_failure_site(e)
            )
            counts.failed += 1
            in_a_row += 1
            if in_a_row == STOP_AFTER_FAILURES:
                log.error("erase_deleted_stopped", kind=kind, failures=in_a_row)
                return
            continue
        in_a_row = 0
        if erased:
            counts.erased += 1
        else:
            counts.skipped += 1


async def _erase_entry(
    entry_id: uuid.UUID, now: datetime, since: datetime, *, whole_diary_waits: bool = True
) -> bool:
    """The entry and, by the database's cascade, everything on it. Its photos stay in their
    owner's library. False if it is no longer due. *whole_diary_waits*: an entry of a diary
    in the trash is left to go, or come back, with the diary."""
    async with db_session() as db:
        # Events, then series claims, then the entry: the order a scan and a cancellation
        # lock in. A scan waiting for the entry has its event or claim already.
        events = await _events_of(db, entry_id, lock=True)
        claims = await _claims_of(db, entry_id, lock=True)
        await db.execute(select(Entry.id).where(Entry.id == entry_id).with_for_update())
        # Asked in a statement of its own: one that waited for the lock sees what the other
        # transaction saved in this table only, not what it saved in others.
        diary_id = await db.scalar(
            select(Entry.diary_id).where(
                Entry.id == entry_id,
                erasing.due(Entry.deleted_at, now, since),
                erasing.entry_may_go() if whole_diary_waits else true(),
            )
        )
        if diary_id is None:
            return False
        # Something joined between the first lock and the entry's: next night, all of it.
        if {e.id for e in await _events_of(db, entry_id)} != {e.id for e in events}:
            return False
        if len(await _claims_of(db, entry_id)) != len(claims):
            return False
        await erasing.remember_erased(db, diary_id, events, claims)
        await db.execute(delete(Entry).where(Entry.id == entry_id))
    return True


async def _events_of(db: AsyncSession, entry_id: uuid.UUID, *, lock: bool = False) -> list[Event]:
    query = select(Event).where(Event.entry_id == entry_id).order_by(Event.id)
    return list(await db.scalars(query.with_for_update() if lock else query))


async def _claims_of(
    db: AsyncSession, entry_id: uuid.UUID, *, lock: bool = False
) -> list[RuleSeriesClaim]:
    query = (
        select(RuleSeriesClaim)
        .where(RuleSeriesClaim.entry_id == entry_id)
        .order_by(RuleSeriesClaim.rule_id, RuleSeriesClaim.recurring_event_id)
    )
    return list(await db.scalars(query.with_for_update() if lock else query))


def _photo_keys(photo: Photo) -> list[str]:
    """Every file the photo can have: those its row names, and the names its sizes are
    stored under, in case one was stored and its row never heard."""
    keys = {photo.s3_key, photo.thumbnail_s3_key, photo.display_s3_key}
    keys |= {f"{photo.user_id}/{photo.id}{size}.enc" for size in ("", "_thumb", "_display")}
    return sorted(key for key in keys if key)


async def _erase_photo(photo_id: uuid.UUID, now: datetime, since: datetime) -> bool:
    """The photo's files, then its row and its links. False if it is no longer due."""
    from app.services.photos import delete_object

    async with db_session() as db:
        await db.execute(select(Photo.id).where(Photo.id == photo_id).with_for_update())
        photo = await db.scalar(
            select(Photo).where(
                Photo.id == photo_id,
                erasing.due(Photo.deleted_at, now, since),
                erasing.photo_may_go(),
            )
        )
        if photo is None:
            return False
        loop = asyncio.get_running_loop()
        for key in _photo_keys(photo):
            await loop.run_in_executor(None, delete_object, key)  # raises if storage refuses
        await db.execute(delete(Photo).where(Photo.id == photo_id))
    return True
