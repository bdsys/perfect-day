"""When something in the trash is erased for good, and what is remembered of it.

A photo or an entry is erased ERASE_AFTER after its `deleted_at` (Andrew, 2026-12-22), by
the nightly job in workers/erase.py. `deleted_at` is the only date on the row that counts.
Nothing at all is erased in the first ERASE_AFTER after the release that brought this in
(`erasing_since`), so what was deleted before it gets its full 30 days as well: people had
never been told it would go.

An erased entry's calendar events go with it. A later scan or backfill reads them from
Google again, and would write the entry anew, so a fingerprint of each is kept.
"""

from __future__ import annotations

import hashlib
import hmac
import uuid
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime, timedelta

from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from sqlalchemy import ColumnElement, and_, exists, false, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models import (
    AdminStatus,
    Diary,
    Entry,
    ErasedHappening,
    Event,
    Photo,
    ReceivedPhoto,
    RuleSeriesClaim,
)

ERASE_AFTER = timedelta(days=30)
# A diary taken out of the trash: its own trash is kept at least this long from then.
AFTER_DIARY_RESTORE = timedelta(days=7)
SINCE_KEY = "trash_erasing_since"


# ---------------------------------------------------------------------------
# When
# ---------------------------------------------------------------------------


async def erasing_since(db: AsyncSession) -> datetime | None:
    """When this feature arrived (migration 0063 records it); None if that is not recorded."""
    row = await db.get(AdminStatus, SINCE_KEY)
    return datetime.fromisoformat(row.value["since"]) if row is not None else None


async def start_clock(db: AsyncSession, now: datetime) -> datetime:
    """`erasing_since`, recorded as *now* if it is missing: the safe side is to wait."""
    await db.execute(
        insert(AdminStatus)
        .values(key=SINCE_KEY, value={"since": now.isoformat()})
        .on_conflict_do_nothing(index_elements=[AdminStatus.key])
    )
    since = await erasing_since(db)
    assert since is not None
    return since


def erases_at(deleted_at: datetime, since: datetime | None) -> datetime:
    """The moment from which the nightly job may erase something deleted at *deleted_at*."""
    return max(deleted_at, since or datetime.now(tz=UTC)) + ERASE_AFTER


def due(column, now: datetime, since: datetime) -> ColumnElement[bool]:
    """`erases_at(column) <= now`, as a condition; never true for something not deleted."""
    if now < since + ERASE_AFTER:
        return false()
    return and_(column.is_not(None), column <= now - ERASE_AFTER)


def entry_may_go() -> ColumnElement[bool]:
    """An entry in the trash of a live diary.

    A deleted diary's entries wait for the diary: it is erased whole or restored whole.
    An admin's soft delete also marks every entry of the diary, and nobody threw those out.
    """
    return and_(
        Entry.deleted_at.is_not(None),
        exists().where(Diary.id == Entry.diary_id, Diary.deleted_at.is_(None)),
    )


def photo_may_go() -> ColumnElement[bool]:
    """A deleted photo that nothing live still needs.

    Entries don't count: a deleted photo is left off every entry it was on, from the moment
    it is deleted. Profile pictures and photos from guests are files of their own. What is
    left are a photo in someone's "Photos sent to you" box, a copy still being made for
    them, and a live diary's cover.
    """
    return and_(
        Photo.deleted_at.is_not(None),
        ~exists().where(ReceivedPhoto.photo_id == Photo.id),
        ~exists().where(
            ReceivedPhoto.source_photo_id == Photo.id, ReceivedPhoto.status == "processing"
        ),
        ~exists().where(Diary.cover_photo_id == Photo.id, Diary.deleted_at.is_(None)),
    )


async def give_trash_time(db: AsyncSession, diary_id: uuid.UUID, now: datetime) -> None:
    """For a diary just restored: entries in its trash stay at least AFTER_DIARY_RESTORE.

    They could not be erased while the diary was deleted, so some may be long overdue and
    would go that same night, before anyone could look.
    """
    latest = now - ERASE_AFTER + AFTER_DIARY_RESTORE
    await db.execute(
        update(Entry)
        .where(Entry.diary_id == diary_id, Entry.deleted_at < latest)
        .values(deleted_at=latest)
        .execution_options(synchronize_session=False)
    )


# ---------------------------------------------------------------------------
# What an erased entry leaves behind
# ---------------------------------------------------------------------------


def _fingerprint(*parts: object) -> str:
    """Keyed, so nobody with a copy of the table alone can test a title against it."""
    key = HKDF(algorithm=SHA256(), length=32, salt=None, info=b"erased-happenings/v1").derive(
        bytes.fromhex(get_settings().master_secret)
    )
    text = "\x1f".join(str(part) for part in parts)
    return hmac.new(key, text.encode(), hashlib.sha256).hexdigest()


def event_fingerprints(event: Event) -> set[str]:
    """How *event* is recognised later: by its own id, or as a copy of the same happening.

    A copy is what twins.are_twins says it is: the same start, and the same iCalUID or
    the same title as rules compare it.
    """
    from app.workers import twins  # which imports workers.rules, which imports this

    if event.source != twins.CALENDAR:
        return set()
    prints = set()
    if event.external_id:
        prints.add(_fingerprint(event.diary_id, "id", event.external_id))
    if event.occurred_at is not None:
        start = event.occurred_at.astimezone(UTC).isoformat()
        payload = event.payload or {}
        if uid := str(payload.get("iCalUID") or ""):
            prints.add(_fingerprint(event.diary_id, "uid", start, uid))
        if title := twins._title(payload):
            prints.add(_fingerprint(event.diary_id, "title", start, title))
    return prints


def _series_fingerprint(diary_id: uuid.UUID, rule_id: uuid.UUID, recurring_event_id: str) -> str:
    return _fingerprint(diary_id, "series", rule_id, recurring_event_id)


async def remember_erased(
    db: AsyncSession,
    diary_id: uuid.UUID,
    events: Iterable[Event],
    claims: Iterable[RuleSeriesClaim],
) -> None:
    prints = {p for event in events for p in event_fingerprints(event)}
    prints |= {_series_fingerprint(diary_id, c.rule_id, c.recurring_event_id) for c in claims}
    if prints:
        await db.execute(
            insert(ErasedHappening)
            .values([{"diary_id": diary_id, "fingerprint": p} for p in sorted(prints)])
            .on_conflict_do_nothing()
        )


async def erased_ids(
    db: AsyncSession, diary_id: uuid.UUID, events: Sequence[Event]
) -> set[uuid.UUID]:
    """Those of the diary's *events* whose entry, or a copy's entry, was erased."""
    prints = {event.id: event_fingerprints(event) for event in events}
    wanted = set().union(*prints.values()) if prints else set()
    if not wanted:
        return set()
    found = set(
        await db.scalars(
            select(ErasedHappening.fingerprint).where(
                ErasedHappening.diary_id == diary_id, ErasedHappening.fingerprint.in_(wanted)
            )
        )
    )
    return {event_id for event_id, mine in prints.items() if mine & found}


async def was_erased(db: AsyncSession, event: Event) -> bool:
    return event.diary_id is not None and bool(await erased_ids(db, event.diary_id, [event]))


async def series_was_erased(
    db: AsyncSession, diary_id: uuid.UUID, rule_id: uuid.UUID, recurring_event_id: str
) -> bool:
    key = (diary_id, _series_fingerprint(diary_id, rule_id, recurring_event_id))
    return await db.get(ErasedHappening, key) is not None
