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
from sqlalchemy import delete, func, select, text, update

from app.models import Entry, EntryPhoto, EntryRuleMatch, Event, Photo, RuleSeriesClaim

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


def _richness(event: _EventLike) -> tuple[int, int, int]:
    p = event.payload or {}
    return (
        1 if str(p.get("location") or "").strip() else 0,
        len(p.get("attendees") or []),
        len(str(p.get("description") or "")),
    )


def collapse[T: _EventLike](events: Sequence[T]) -> list[T]:
    """*events* with each happening once, in their order.

    Of a set of twins the copy with the most details stands for them all (a place, then
    more guests, then a longer description), at the place of the first one.
    """
    groups: list[list[T]] = []
    for event in events:
        for group in groups:
            if are_twins(group[0], event):
                group.append(event)
                break
        else:
            groups.append([event])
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
    """The other events of *event*'s diary that are its twins, oldest stored first."""
    if event.source != CALENDAR or event.occurred_at is None:
        return []
    rows = await db.execute(
        select(Event)
        .where(
            Event.diary_id == event.diary_id,
            Event.source == CALENDAR,
            Event.occurred_at == event.occurred_at,
            Event.id != event.id,
        )
        .order_by(Event.created_at, Event.id)
    )
    return [other for other in rows.scalars() if are_twins(event, other)]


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
    its text or added a photo, not published) all of whose events are twins of events on
    one other live entry. Its events move to that entry, its rule matches and series claims
    follow them, and it goes to the trash, where the parent can restore it. Of two such
    drafts the older stays. Nothing a person touched is ever moved or trashed.

    Returns the drafts that went to the trash. Commits.
    """
    from app.workers.event_changes import is_untouched_auto_draft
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
        by_start: dict[datetime, list[tuple[Event, Entry]]] = {}
        for event, entry in rows:
            by_start.setdefault(event.occurred_at, []).append((event, entry))  # type: ignore[arg-type]
        candidates: dict[uuid.UUID, Entry] = {}
        for pairs in by_start.values():
            entries = {entry.id for _, entry in pairs}
            if len(entries) < 2:
                continue
            for event, entry in pairs:
                if is_untouched_auto_draft(entry) and any(
                    other_entry.id != entry.id and are_twins(event, other_event)
                    for other_event, other_entry in pairs
                ):
                    candidates[entry.id] = entry
        if not candidates:
            return merged

        events_of: dict[uuid.UUID, list[Event]] = {}
        for event, entry in rows:
            events_of.setdefault(entry.id, []).append(event)
        all_events = [event for event, _ in rows]
        entry_by_id = {entry.id: entry for _, entry in rows}

        # Oldest first: of two duplicate drafts the newer goes into the older.
        for entry in sorted(candidates.values(), key=_age):
            own = events_of.get(entry.id, [])
            keeper_id = _keeper_for(entry, own, all_events, entry_by_id)
            if keeper_id is None or await _has_photos(db, entry.id):
                continue
            # A parent may be editing it right now: look again under a lock. Its events
            # first, then the entry: the order a cancellation locks in.
            await db.execute(select(Event.id).where(Event.entry_id == entry.id).with_for_update())
            await db.refresh(entry, with_for_update=True)
            if not is_untouched_auto_draft(entry):
                continue
            await _fold_into(db, entry, keeper_id, own)
            events_of.setdefault(keeper_id, []).extend(events_of.pop(entry.id, []))
            merged.add(entry.id)
            log.info("twin_draft_merged", entry_id=str(entry.id), into=str(keeper_id))
    return merged


def _age(entry: Entry) -> tuple[datetime, str]:
    return (entry.created_at, str(entry.id))


def _keeper_for(
    entry: Entry, own: list[Event], all_events: list[Event], entry_by_id: dict[uuid.UUID, Entry]
) -> uuid.UUID | None:
    """The live entry *entry* folds into, or None.

    It must hold a twin of every event of *entry*. An untouched draft newer than *entry*
    doesn't count: that one is the duplicate. Of several, the oldest.
    """
    from app.workers.event_changes import is_untouched_auto_draft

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
        and not (is_untouched_auto_draft(entry_by_id[k]) and _age(entry_by_id[k]) > _age(entry))
    ]
    return min(usable, key=_age).id if usable else None


async def _has_photos(db: AsyncSession, entry_id: uuid.UUID) -> bool:
    count = (
        await db.execute(
            select(func.count())
            .select_from(EntryPhoto)
            .join(Photo, Photo.id == EntryPhoto.photo_id)
            .where(EntryPhoto.entry_id == entry_id, Photo.deleted_at.is_(None))
        )
    ).scalar_one()
    return count > 0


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
