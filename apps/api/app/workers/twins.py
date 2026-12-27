"""Copies of one happening in the calendar ("twins"): one entry, not one each (row 101).

A happening can reach a diary's calendar more than once: both parents put "Swim lesson"
in, a parent adds what the school's invite already added, Gmail adds a booking the parent
also typed. Google gives each copy its own event id, so each was stored as its own event
and made its own draft.

Two calendar events of one diary are twins when they start at the same moment and either
carry the same iCalUID (Google's id for one meeting across calendars) or have the same
title as rules compare it (``fold``: capitals, spacing and apostrophes don't count). An
empty title matches nothing. The ends may differ: the copy one parent typed often has a
different end from the invite.

What follows from it (design/06-scan-worker.md § Twins):
- A twin of an event that is on an entry joins that entry instead of making another
  (``evaluate_event_against_rules``, ``POST .../entries/from-event``). A twin whose entry
  is in the trash makes none: the parent already threw that happening out.
- The draft, the fallback body and the entry page count a happening once (``collapse``).
- The picker lists a happening once, and not at all when it is already in the diary.
- The name rule's past picks count a happening once.
- Duplicates made before this are merged at the end of each scan (``merge_twin_drafts``).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Protocol

import structlog
from sqlalchemy import delete, exists, func, or_, select, text, update

from app.models import Diary, Entry, EntryRuleMatch, Event, PhotoImport, RuleSeriesClaim
from app.services.calendar_choice import turned_on
from app.services.private_events import is_open, is_private, is_unread

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

log = structlog.get_logger()

CALENDAR = "google_calendar"


class _EventLike(Protocol):
    id: uuid.UUID
    source: str
    occurred_at: datetime | None
    payload: dict


def _title(payload: dict) -> str:
    from app.workers.rules import fold  # rules imports this module

    return fold(str(payload.get("summary") or ""))


def are_twins(a: _EventLike, b: _EventLike) -> bool:
    """Whether *a* and *b* are copies of one happening (see the module docstring)."""
    if a.source != CALENDAR or b.source != CALENDAR or (a.id is not None and a.id == b.id):
        return False
    if a.occurred_at is None or a.occurred_at != b.occurred_at:
        return False
    pa, pb = a.payload or {}, b.payload or {}
    uid = str(pa.get("iCalUID") or "")
    if uid and uid == str(pb.get("iCalUID") or ""):
        return True
    title = _title(pa)
    return bool(title) and title == _title(pb)


def _richness(event: _EventLike) -> tuple[int, int, int, int]:
    p = event.payload or {}
    return (
        # Someone else's private event comes without its title (row 56).
        1 if _title(p) else 0,
        1 if str(p.get("location") or "").strip() else 0,
        len(p.get("attendees") or []),
        len(str(p.get("description") or "")),
    )


def collapse[T: _EventLike](events: Sequence[T]) -> list[T]:
    """*events* with each happening once, in their order.

    Of a set of twins the copy with the most details stands for them all (a title, a place,
    then more guests, then a longer description), at the place of the first one.
    """
    groups: list[list[T]] = []
    for event in events:
        # Twins of a twin belong together: one copy may share an iCalUID with the second
        # and a title with the third.
        mine = [g for g in groups if any(are_twins(other, event) for other in g)]
        if not mine:
            groups.append([event])
            continue
        for group in mine[1:]:
            mine[0].extend(group)
            groups.remove(group)
        mine[0].append(event)
    # max keeps the first of equals, so the result doesn't depend on anything but order.
    return [max(group, key=_richness) for group in groups]


async def lock_happening(
    db: AsyncSession, diary_id: uuid.UUID, occurred_at: datetime | None
) -> None:
    """Hold, until commit, the happening at *occurred_at* in the diary: twins start together.

    Two copies evaluated at once would otherwise each find no entry and make one. Taken
    after the name rule and before any event row, the order evaluation locks in.
    """
    if occurred_at is None:
        return
    key = f"twins:{diary_id}:{occurred_at.astimezone(UTC).isoformat()}"
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": key})


async def twins_of(db: AsyncSession, event: Event) -> list[Event]:
    """The other events of *event*'s diary that are its twins, oldest stored first.

    One from a calendar that is off counts only if it is already on an entry (row 76).
    """
    if event.source != CALENDAR or event.occurred_at is None:
        return []
    rows = await db.execute(
        select(Event)
        .where(
            Event.diary_id == event.diary_id,
            Event.source == CALENDAR,
            Event.occurred_at == event.occurred_at,
            Event.id != event.id,
            or_(Event.entry_id.is_not(None), turned_on()),
        )
        .order_by(Event.created_at, Event.id)
    )
    return [other for other in rows.scalars() if are_twins(event, other)]


async def has_private_copy(db: AsyncSession, event: Event) -> bool:
    """Whether the happening is marked private in another of the diary's calendars."""
    return any(is_private(other.payload) for other in await twins_of(db, event))


async def has_unread_copy(db: AsyncSession, event: Event) -> bool:
    """Whether Google hasn't told yet if a copy in another calendar is private."""
    return any(is_unread(other) for other in await twins_of(db, event))


async def held_back_copies(db: AsyncSession, events: Sequence[Event]) -> list[Event]:
    """Copies of *events*, on an entry or not, that are private or may be (is_unread)."""
    starts = {(e.diary_id, e.occurred_at) for e in events if e.source == CALENDAR}
    if not any(diary_id and start for diary_id, start in starts):
        return []
    rows = await db.execute(
        select(Event).where(
            Event.diary_id.in_({diary_id for diary_id, _ in starts}),
            Event.occurred_at.in_({start for _, start in starts}),
            ~is_open(),
            or_(Event.entry_id.is_not(None), turned_on()),
        )
    )
    return [copy for copy in rows.scalars() if any(are_twins(copy, e) for e in events)]


async def join_copies(db: AsyncSession, event: Event, entry_id: uuid.UUID) -> None:
    """Put *event*'s copies that are over and on no entry on *entry_id* with it.

    One that has not ended is left alone, like any event: it joins when it is evaluated.
    """
    now = datetime.now(tz=UTC)
    for copy in await twins_of(db, event):
        if copy.entry_id is None and (copy.ends_at is None or copy.ends_at <= now):
            copy.entry_id = entry_id


async def twin_entry(db: AsyncSession, event: Event) -> tuple[uuid.UUID | None, bool]:
    """The entry a twin of *event* is on, and whether one of them is in the trash.

    Returns ``(live entry id, trashed)``: the oldest live entry a twin is on, else None;
    ``trashed`` is True when a twin is on an entry in the trash.
    """
    entry_ids = {t.entry_id for t in await twins_of(db, event) if t.entry_id is not None}
    if not entry_ids:
        return None, False
    rows = (
        await db.execute(
            select(Entry.id, Entry.deleted_at)
            .where(Entry.id.in_(entry_ids))
            .order_by(Entry.created_at, Entry.id)
        )
    ).all()
    live = [entry_id for entry_id, deleted_at in rows if deleted_at is None]
    return (live[0] if live else None), len(live) < len(rows)


# ---------------------------------------------------------------------------
# Duplicates made before twins were recognised
# ---------------------------------------------------------------------------


async def merge_twin_drafts(diary_id: uuid.UUID) -> set[uuid.UUID]:
    """Fold each duplicate draft of the diary into the entry its twins are on.

    A duplicate is an untouched AI draft (a rule or a calendar pick made it, nobody edited
    its text, set its place, time zone or date, or added a photo, not published) all of
    whose events are twins of events on one other live entry. Its events move to that entry, its
    rule matches and series claims follow them, and it goes to the trash, where the parent
    can restore it. Of two such drafts the older stays, or the one the AI wrote when the
    other has only the plain list of events. Nothing a person touched is ever moved or
    trashed.

    Returns the drafts that went to the trash. Commits after each one, so no lock is held
    longer than one draft takes.
    """
    from app.workers.tasks import queue_location_refresh
    from app.workers.utils import db_session

    merged: set[uuid.UUID] = set()
    on_live_entry = (
        Event.diary_id == diary_id,
        Event.source == CALENDAR,
        Event.occurred_at.is_not(None),
        Entry.deleted_at.is_(None),
    )
    async with db_session() as db:
        # Only starts with events on two or more live entries can hold a duplicate.
        shared_starts = (
            select(Event.occurred_at)
            .join(Entry, Entry.id == Event.entry_id)
            .where(*on_live_entry)
            .group_by(Event.occurred_at)
            .having(func.count(func.distinct(Event.entry_id)) > 1)
        )
        # Every calendar event on a live entry that has an event at one of those starts.
        entries_there = (
            select(Event.entry_id)
            .join(Entry, Entry.id == Event.entry_id)
            .where(*on_live_entry, Event.occurred_at.in_(shared_starts))
        )
        rows = (
            await db.execute(
                select(Event, Entry)
                .join(Entry, Entry.id == Event.entry_id)
                .where(*on_live_entry, Event.entry_id.in_(entries_there))
                .order_by(Entry.created_at, Entry.id, Event.id)
            )
        ).all()
        if not rows:
            return merged
        tz_name = (
            await db.execute(select(Diary.timezone).where(Diary.id == diary_id))
        ).scalar_one()
        events_of: dict[uuid.UUID, list[Event]] = {}
        by_start: dict[datetime, list[tuple[Event, Entry]]] = {}
        for event, entry in rows:
            events_of.setdefault(entry.id, []).append(event)
            by_start.setdefault(event.occurred_at, []).append((event, entry))  # type: ignore[arg-type]
        candidates: dict[uuid.UUID, Entry] = {}
        for pairs in by_start.values():
            entries = {entry.id for _, entry in pairs}
            if len(entries) < 2:
                continue
            for event, entry in pairs:
                if _is_untouched(entry, events_of[entry.id], tz_name) and any(
                    other_entry.id != entry.id and are_twins(event, other_event)
                    for other_event, other_entry in pairs
                ):
                    candidates[entry.id] = entry
        if not candidates:
            return merged

        all_events = [event for event, _ in rows]
        entry_by_id = {entry.id: entry for _, entry in rows}

        # Best first: of two duplicate drafts the later in this order goes into the other.
        for entry in sorted(candidates.values(), key=_rank):
            keeper_id = _keeper_for(
                entry, events_of[entry.id], all_events, entry_by_id, untouched=set(candidates)
            )
            if keeper_id is None:
                continue
            own = await _lock_and_recheck(db, entry.id, keeper_id, tz_name)
            if own:
                await _fold_into(db, entry, keeper_id, own)
                merged.add(entry.id)
                log.info("twin_draft_merged", entry_id=str(entry.id), into=str(keeper_id))
            await db.commit()
            if own:
                # The kept entry may have had no place, and the copy that joined the address.
                queue_location_refresh(keeper_id)  # logs a queue outage itself
    return merged


def _is_untouched(entry: Entry, events: list[Event], tz_name: str) -> bool:
    """An AI draft no person has put anything into, as far as it and its events say.

    Stricter than is_untouched_auto_draft, which is about the text: a place, a time zone or
    a date a parent chose doesn't change body_source, and would be lost with the draft.
    Who set a date isn't recorded, so any date its events don't give counts as a parent's.
    """
    from app.workers.event_changes import is_untouched_auto_draft
    from app.workers.tz_utils import entry_dates_from_events

    if (
        not is_untouched_auto_draft(entry)
        or entry.location_source == "parent"
        or entry.tz_override is not None
    ):
        return False
    dates = entry_dates_from_events([e.payload or {} for e in events], tz_name)
    if dates is None or entry.entry_date != dates[0]:
        return False
    # Rules leave the end out unless told to span days; a pick always sets it.
    return entry.entry_end_date == dates[1] or (
        entry.entry_end_date is None and entry.creation_source == "rule"
    )


async def _photos_coming(db: AsyncSession, entry_id: uuid.UUID) -> bool:
    """Whether someone is choosing Google photos for the entry, or they are being copied."""
    return bool(
        await db.scalar(
            select(
                exists().where(
                    PhotoImport.entry_id == entry_id,
                    PhotoImport.status.in_(("waiting", "copying")),
                )
            )
        )
    )


async def _lock_and_recheck(
    db: AsyncSession, entry_id: uuid.UUID, keeper_id: uuid.UUID, tz_name: str
) -> list[Event]:
    """Lock the draft and the entry it would join; the events to move if it still is a
    duplicate of that entry, else none.

    Everything read before the locks may be out of date: a parent may be editing or
    deleting either one, adding a photo, or another event may have joined. If anything
    doesn't hold any more the draft stays, and the next scan looks again.

    Locks the draft's events, then the entries: the order a cancellation locks in. An
    event that joined after the first lock is never locked here, only noticed, so the two
    can't wait for each other.
    """
    from app.workers.event_changes import entry_has_photos

    locked = set(
        (
            await db.execute(
                select(Event.id)
                .where(Event.entry_id == entry_id)
                .order_by(Event.id)
                .with_for_update()
            )
        ).scalars()
    )
    # FOR UPDATE also holds off a new photo or event: their foreign keys need the row. One
    # that waited finds the draft in the trash (routers/v1/entries.py, lock_live_entry).
    entries = {
        e.id: e
        for e in (
            await db.execute(
                select(Entry)
                .where(Entry.id.in_([entry_id, keeper_id]))
                .order_by(Entry.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalars()
    }
    entry, keeper = entries.get(entry_id), entries.get(keeper_id)
    if entry is None or keeper is None or keeper.deleted_at is not None:
        return []
    if await entry_has_photos(db, entry_id) or await _photos_coming(db, entry_id):
        return []

    events = list(
        (
            await db.execute(
                select(Event)
                .where(Event.entry_id.in_([entry_id, keeper_id]))
                .execution_options(populate_existing=True)
            )
        ).scalars()
    )
    own = [e for e in events if e.entry_id == entry_id]
    kept = [e for e in events if e.entry_id == keeper_id]
    if {e.id for e in own} != locked or not _is_untouched(entry, own, tz_name):
        return []
    if not all(any(are_twins(event, other) for other in kept) for event in own):
        return []
    return own


def _rank(entry: Entry) -> tuple[bool, datetime, str]:
    """Which of two drafts to keep, the lower: the AI's over the plain list, then the older."""
    return (entry.body_source == "fallback", entry.created_at, str(entry.id))


def _keeper_for(
    entry: Entry,
    own: list[Event],
    all_events: list[Event],
    entry_by_id: dict[uuid.UUID, Entry],
    *,
    untouched: set[uuid.UUID],
) -> uuid.UUID | None:
    """The live entry *entry* folds into, or None.

    It must hold a twin of every event of *entry*. An untouched draft that comes after
    *entry* in _rank doesn't count: that one is the duplicate. Of several, the first.
    """
    keepers: set[uuid.UUID] | None = None
    for event in own:
        holding = {
            other.entry_id
            for other in all_events
            if other.entry_id is not None and other.entry_id != entry.id and are_twins(event, other)
        }
        keepers = holding if keepers is None else keepers & holding
        if not keepers:
            return None
    usable = [
        entry_by_id[k]
        for k in keepers or ()
        if entry_by_id[k].deleted_at is None
        and not (k in untouched and _rank(entry_by_id[k]) > _rank(entry))
    ]
    return min(usable, key=_rank).id if usable else None


async def _fold_into(
    db: AsyncSession, entry: Entry, keeper_id: uuid.UUID, own: list[Event]
) -> None:
    for event in own:
        event.entry_id = keeper_id
    await db.flush()

    kept_rules = set(
        (
            await db.execute(
                select(EntryRuleMatch.rule_id).where(EntryRuleMatch.entry_id == keeper_id)
            )
        ).scalars()
    )
    for rule_id in (
        await db.execute(select(EntryRuleMatch.rule_id).where(EntryRuleMatch.entry_id == entry.id))
    ).scalars():
        if rule_id not in kept_rules:
            db.add(EntryRuleMatch(entry_id=keeper_id, rule_id=rule_id))
    await db.execute(delete(EntryRuleMatch).where(EntryRuleMatch.entry_id == entry.id))
    # A later instance of the series joins the kept entry, where its twin goes too.
    await db.execute(
        update(RuleSeriesClaim)
        .where(RuleSeriesClaim.entry_id == entry.id)
        .values(entry_id=keeper_id)
        .execution_options(synchronize_session=False)
    )
    entry.deleted_at = datetime.now(tz=UTC)
