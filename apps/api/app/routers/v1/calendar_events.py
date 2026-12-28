"""Endpoints for listing unattached calendar events and creating entries from them."""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, date, datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user
from app.core.database import get_db
from app.models import Entry, Event, User
from app.routers.v1.diaries import _get_diary_or_404
from app.routers.v1.entries import EntryOut, _entry_out_from_orm
from app.services.ai_draft_jobs import ai_statuses
from app.services.calendar_choice import turned_on
from app.services.private_events import is_private
from app.services.read_only import ensure_diary_writable
from app.workers import twins
from app.workers.tasks import enqueue_entry_draft, queue_location_refresh

log = logging.getLogger(__name__)

router = APIRouter(tags=["calendar_events"])


class CalendarEventSummary(BaseModel):
    id: uuid.UUID
    summary: str
    description: str
    location: str
    occurred_at: datetime | None
    start: dict
    end: dict
    attendees: list[dict]
    status: str
    private: bool  # marked private in Google, this copy or one in another calendar

    model_config = {"from_attributes": False}


class CreateFromEventBody(BaseModel):
    event_id: uuid.UUID


def _calendar_event_summary(event: Event, *, private: bool) -> CalendarEventSummary:
    p = event.payload or {}
    return CalendarEventSummary(
        id=event.id,
        summary=p.get("summary", ""),
        description=p.get("description", ""),
        location=p.get("location", ""),
        occurred_at=event.occurred_at,
        start=p.get("start", {}),
        end=p.get("end", {}),
        attendees=p.get("attendees", []),
        status=p.get("status", ""),
        private=private,
    )


@router.get(
    "/diaries/{diary_id}/calendar-events",
    response_model=list[CalendarEventSummary],
)
async def list_calendar_events(
    diary_id: uuid.UUID,
    attached: bool = Query(False),
    from_date: date | None = Query(None, alias="from"),
    to_date: date | None = Query(None, alias="to"),
    limit: int = Query(50, ge=1, le=1000),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> list[CalendarEventSummary]:
    """List events synced to this diary. By default returns only unattached events.

    Owner only: the events are a copy of the owner's own calendar, including
    events that have nothing to do with the diary (S-11, decision 2026-11-12).
    """
    await _get_diary_or_404(diary_id, user, db, require_owner=True)

    q = select(Event).where(Event.diary_id == diary_id)
    if not attached:
        # The picker: an entry can only be written about something that has
        # happened. An event with no known end counts as over.
        q = q.where(
            Event.entry_id.is_(None),
            or_(Event.ends_at.is_(None), Event.ends_at <= func.now()),
            turned_on(),
        )
    if from_date:
        q = q.where(Event.occurred_at >= datetime.combine(from_date, datetime.min.time()))
    if to_date:
        q = q.where(Event.occurred_at <= datetime.combine(to_date, datetime.max.time()))
    q = q.order_by(Event.occurred_at.desc(), Event.created_at, Event.id).limit(limit)

    events = list((await db.execute(q)).scalars())
    private = [e for e in events if is_private(e.payload)]
    if not attached:
        # One row per happening (row 101), and none for one already in the diary.
        events = [
            e
            for e in await _without_twins(db, diary_id, events)
            # Someone else's private event: Google gives neither title nor details, so there
            # is nothing to write an entry from.
            if not (is_private(e.payload) and not (e.payload or {}).get("summary"))
        ]
    return [
        _calendar_event_summary(
            e,
            private=is_private(e.payload)
            or any(is_private(p.payload) and twins.are_twins(e, p) for p in private),
        )
        for e in events
    ]


async def _without_twins(db: AsyncSession, diary_id: uuid.UUID, events: list[Event]) -> list[Event]:
    """*events* (unattached) less copies of one happening, and less any whose twin is on a
    live entry. A twin on an entry in the trash doesn't hide it: the picker can bring it back."""
    starts = {e.occurred_at for e in events if e.occurred_at is not None}
    if not starts:
        return events
    in_diary = list(
        (
            await db.execute(
                select(Event)
                .join(Entry, Entry.id == Event.entry_id)
                .where(
                    Event.diary_id == diary_id,
                    Event.occurred_at.in_(starts),
                    Entry.deleted_at.is_(None),
                )
            )
        ).scalars()
    )
    return twins.collapse(
        [e for e in events if not any(twins.are_twins(e, other) for other in in_diary)]
    )


@router.post(
    "/diaries/{diary_id}/entries/from-event",
    response_model=EntryOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_entry_from_event(
    diary_id: uuid.UUID,
    body: CreateFromEventBody,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> EntryOut:
    from app.workers.tz_utils import google_event_to_entry_date

    # Owner only, like the list it is picked from (S-11, decision 2026-11-12).
    diary, _ = await _get_diary_or_404(diary_id, user, db, require_owner=True)
    await ensure_diary_writable(db, diary)

    # The happening before the event, as rule evaluation locks (row 101).
    occurred_at = (
        await db.execute(
            select(Event.occurred_at).where(Event.id == body.event_id, Event.diary_id == diary_id)
        )
    ).scalar_one_or_none()
    await twins.lock_happening(db, diary_id, occurred_at)

    event_result = await db.execute(
        select(Event)
        .where(Event.id == body.event_id, or_(Event.entry_id.is_not(None), turned_on()))
        .with_for_update()
    )
    event = event_result.scalar_one_or_none()

    if event is None or event.diary_id != diary_id:
        raise HTTPException(status_code=404, detail="event_not_found")

    if event.entry_id is not None:
        raise HTTPException(status_code=409, detail="event_already_attached")

    if event.ends_at is not None and event.ends_at > datetime.now(tz=UTC):
        raise HTTPException(status_code=409, detail="event_not_ended")

    # Its copies (row 101). One already on a live entry: this copy joins it, and that
    # entry is the answer. Otherwise the copies that have no entry go on the new one.
    live_entry_id, _ = await twins.twin_entry(db, event)
    if live_entry_id is not None:
        event.entry_id = live_entry_id
        await db.flush()
        existing = await db.get(Entry, live_entry_id)
        assert existing is not None
        await db.refresh(
            existing, ["events", "rule_matches", "llm_generations", "entry_photos", "enrichments", "tag_rows"]
        )
        out = _entry_out_from_orm(existing, diary, can_edit=True, exact_places=True)
        await db.commit()
        queue_location_refresh(live_entry_id)  # this copy may be the one with the address
        try:
            out.ai_status = (await ai_statuses(db, [out.id])).get(out.id)
        except Exception:
            log.warning("Failed to read ai_status for entry %s", out.id, exc_info=True)
            await db.rollback()
        return out

    p = event.payload or {}
    raw_event = {"start": p.get("start", {}), "end": p.get("end", {})}
    entry_date, entry_end_date = google_event_to_entry_date(raw_event, diary.timezone)
    if entry_date is None:
        from datetime import date as _date

        entry_date = event.occurred_at.date() if event.occurred_at else _date.today()

    entry = Entry(
        diary_id=diary_id,
        entry_date=entry_date,
        entry_end_date=entry_end_date,
        status="draft",
        created_by="manual",
        created_by_user_id=user.id,  # row 100: new for everyone else
        creation_source="calendar_pick",
    )
    db.add(entry)
    await db.flush()

    event.entry_id = entry.id
    await twins.join_copies(db, event, entry.id)
    await db.flush()
    await db.refresh(
        entry, ["events", "rule_matches", "llm_generations", "entry_photos", "enrichments", "tag_rows"]
    )
    out = _entry_out_from_orm(entry, diary, can_edit=True, exact_places=True)  # owner-only route
    # Commit before queuing so the worker can see the entry and its event.
    await db.commit()

    try:
        await enqueue_entry_draft(out.id, requested_by=user.id)
    except Exception:
        import logging

        logging.getLogger(__name__).exception(
            "Failed to queue generate_entry_draft for entry %s", out.id
        )

    # Report the queued draft, as regenerate does (row 38). Best-effort: everything
    # above is committed, so on failure roll back the read and answer without it.
    try:
        out.ai_status = (await ai_statuses(db, [out.id])).get(out.id)
    except Exception:
        log.warning("Failed to read ai_status for entry %s", out.id, exc_info=True)
        await db.rollback()

    return out
