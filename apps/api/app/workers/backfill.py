"""Calendar backfill: pull historical events for a date range."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from typing import NamedTuple

import structlog

from app.workers.utils import db_session

log = structlog.get_logger()


class BackfillLocked(Exception):
    """Another scan or backfill holds this diary's scan lock; try again later."""


class BackfillCounts(NamedTuple):
    events_ingested: int  # events saved
    entries_created: int  # entries made by this backfill, not ones its events joined
    events_failed: int  # events that couldn't be saved or checked
    calendars_failed: int = 0  # calendars left out, or read only in part


def failed_events_message(failed: int) -> str | None:
    """What the person sees when some events failed; None when none did."""
    if failed <= 0:
        return None
    if failed == 1:
        return "1 event couldn't be saved or checked. Run the backfill again to retry it."
    return f"{failed} events couldn't be saved or checked. Run the backfill again to retry them."


def problems_message(counts: BackfillCounts) -> str | None:
    """What the person sees when the backfill finished but left something out."""
    calendars = None
    if counts.calendars_failed:
        calendars = (
            "One of your calendars couldn't be read, so its events are missing. "
            "Check your calendars in the diary's settings, or run the backfill again."
        )
    parts = [p for p in (calendars, failed_events_message(counts.events_failed)) if p]
    return " ".join(parts) or None


def _iter_week_chunks(
    from_date: date, to_date: date
) -> Iterator[tuple[date, date]]:
    """Yield (chunk_start, chunk_end_inclusive) windows of up to 7 days.

    Each chunk starts the day after the previous one ends, so no day is fetched
    twice. The final chunk may be shorter; if from_date == to_date, yields (d, d).
    """
    cur = from_date
    while cur <= to_date:
        nxt = min(cur + timedelta(days=6), to_date)
        yield (cur, nxt)
        cur = nxt + timedelta(days=1)


def _midnight(day: date) -> datetime:
    return datetime.combine(day, datetime.min.time(), tzinfo=UTC)


async def run_backfill(
    backfill_run_id: uuid.UUID,
    diary_id: uuid.UUID,
    from_date: date,
    to_date: date,
    access_token: str,
    diary_timezone: str,
) -> BackfillCounts:
    """Weekly-chunked backfill with scan_lock, heartbeat, and cancellation.

    Acquires scan_lock:{diary_id} (30-min TTL + 5-min heartbeat).
    Re-reads BackfillRun.status at each chunk boundary; breaks if cancelled.
    Each event is ingested in process, then the chunk's ended events have their
    rules run in process, so the counts are what actually happened. The name
    rule's 30-day limit is lifted inside the backfill's dates.

    An event that can't be saved, or that the rules can't be run on, is logged
    (id and error type only) and skipped. So is a calendar that can't be read, for the rest
    of the run, unless it is the only one left: then the run fails.

    Returns the events saved, the entries this backfill created, and the events
    skipped, except those outside the dates, which the next scan tries again.
    Raises BackfillLocked if the lock is already held.
    """
    import asyncio

    from sqlalchemy import select

    import app.workers.tasks as _tasks
    from app.core.dependencies import get_redis
    from app.models import BackfillRun, Event
    from app.services.calendar_choice import MAIN_CALENDAR, chosen_rows
    from app.workers.calendar_sync import token_refused

    r = get_redis()
    lock_key = f"scan_lock:{diary_id}"
    acquired = await r.set(lock_key, "1", nx=True, ex=1800)
    if not acquired:
        log.info("backfill_locked", diary_id=str(diary_id))
        raise BackfillLocked(str(diary_id))

    heartbeat_task = asyncio.create_task(_tasks._heartbeat(r, lock_key))
    try:
        async with db_session() as db:
            rows = await chosen_rows(db, diary_id)
        calendar_ids = [row.google_calendar_id for row in rows if row.enabled]
        if not rows:
            calendar_ids = [MAIN_CALENDAR]
        calendars_failed = 0

        headers = {"Authorization": f"Bearer {access_token}"}
        total_events = 0
        failed_events = 0
        entry_ids: set[uuid.UUID] = set()
        unchecked: set[uuid.UUID] = set()  # events the rules failed on

        for chunk_start, chunk_end in _iter_week_chunks(from_date, to_date):
            async with db_session() as db:
                cur_status = (
                    await db.execute(
                        select(BackfillRun.status).where(BackfillRun.id == backfill_run_id)
                    )
                ).scalar_one_or_none()
            if cur_status == "cancelled":
                log.info("backfill_cancelled", backfill_run_id=str(backfill_run_id))
                break

            starts = _midnight(chunk_start)
            ends = _midnight(chunk_end + timedelta(days=1))
            time_min = starts.isoformat()
            time_max = ends.isoformat()

            for calendar_id in list(calendar_ids):
                try:
                    events = await _fetch_events_range(calendar_id, headers, time_min, time_max)
                except Exception as exc:
                    if len(calendar_ids) == 1 or token_refused(exc):
                        raise
                    # Not its id, nor the error's text, which holds it: often an email address.
                    log.warning("backfill_calendar_failed", error_class=type(exc).__name__)
                    calendar_ids.remove(calendar_id)
                    calendars_failed += 1
                    continue
                for event in events:
                    if event.get("status") == "cancelled":
                        continue
                    # Rules are run below, for the whole chunk, not queued per event.
                    try:
                        event_id = await _tasks._ingest_calendar_event(
                            event,
                            diary_id,
                            diary_timezone,
                            calendar_id=calendar_id,
                            queue_evaluation=False,
                        )
                    except Exception as exc:
                        # Never log the event's text or the error message: both
                        # can carry calendar details.
                        failed_events += 1
                        log.warning(
                            "backfill_event_ingest_failed",
                            event_id=event.get("id"),
                            error_class=type(exc).__name__,
                        )
                        continue
                    if event_id is not None:
                        total_events += 1

            # TODO(item-15): call group_events_into_entries for this chunk once it exists.

            # Weather is not fetched here: generate_entry_draft adds it to each draft.
            made, failed = await _tasks.sweep_due_events(diary_id, name_dates=(starts, ends))
            entry_ids |= made
            unchecked |= failed
            # Most days were checked by an earlier scan, with the name rule's limit on.
            name_run = await _tasks.run_name_rule(diary_id, starts, ends)
            entry_ids |= name_run.entry_ids
            unchecked |= name_run.failed

            await asyncio.sleep(2)

        if unchecked:
            # The sweep goes past the dates; only the events inside them are reported.
            async with db_session() as db:
                in_dates = await db.execute(
                    select(Event.id).where(
                        Event.id.in_(unchecked),
                        _tasks._event_in_dates(
                            _midnight(from_date), _midnight(to_date + timedelta(days=1))
                        ),
                    )
                )
                failed_events += len(in_dates.all())

        return BackfillCounts(total_events, len(entry_ids), failed_events, calendars_failed)
    finally:
        heartbeat_task.cancel()
        await r.delete(lock_key)


async def _fetch_events_range(
    calendar_id: str,
    headers: dict,
    time_min: str,
    time_max: str,
    max_retries: int = 3,
) -> list[dict]:
    import asyncio

    import httpx

    from app.workers.calendar_sync import (
        MAX_RATE_LIMIT_WAITS,
        _retry_after_seconds,
        events_url,
        rate_limited,
    )

    url = events_url(calendar_id)
    params: dict = {
        "maxResults": 250,
        "singleEvents": "true",
        "orderBy": "startTime",
        "timeMin": time_min,
        "timeMax": time_max,
    }

    all_events: list[dict] = []
    rate_limit_waits = 0

    for attempt in range(max_retries):
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                while True:
                    resp = await client.get(url, headers=headers, params=params)

                    if rate_limited(resp) and rate_limit_waits < MAX_RATE_LIMIT_WAITS:
                        rate_limit_waits += 1
                        retry_after = _retry_after_seconds(resp, 2**attempt)
                        log.warning("backfill_rate_limited", retry_after=retry_after)
                        await asyncio.sleep(retry_after)
                        continue

                    resp.raise_for_status()
                    data = resp.json()
                    all_events.extend(data.get("items", []))

                    next_page = data.get("nextPageToken")
                    if next_page:
                        params["pageToken"] = next_page
                    else:
                        break
            break
        except httpx.HTTPStatusError:
            if attempt == max_retries - 1:
                raise
            await asyncio.sleep(4**attempt)

    return all_events
