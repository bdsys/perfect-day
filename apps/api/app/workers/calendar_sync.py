"""Google Calendar incremental sync."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import httpx
import structlog

from app.workers.utils import db_session

log = structlog.get_logger()

CALENDAR_LIST_URL = "https://www.googleapis.com/calendar/v3/calendars/{calendarId}/events"
DEFAULT_SCAN_PAST_DAYS = 90
DEFAULT_SCAN_FUTURE_DAYS = 90
# How many 429 responses one fetch tolerates before giving up. Without a cap a
# calendar that keeps answering 429 holds the scan lock (and its heartbeat) forever.
MAX_RATE_LIMIT_WAITS = 5


def _retry_after_seconds(resp: httpx.Response, default: int) -> int:
    """Seconds to wait after a 429, capped at 16. Retry-After may be an HTTP date."""
    try:
        return min(int(resp.headers.get("Retry-After", default)), 16)
    except (TypeError, ValueError):
        return min(default, 16)


def _scan_window(
    past_days: int = DEFAULT_SCAN_PAST_DAYS,
    future_days: int = DEFAULT_SCAN_FUTURE_DAYS,
) -> tuple[datetime, datetime]:
    now = datetime.now(tz=UTC)
    return (now - timedelta(days=past_days), now + timedelta(days=future_days))


async def sync_calendar(
    diary_id: uuid.UUID,
    access_token: str,
    diary_timezone: str,
    past_days: int | None = None,
    future_days: int | None = None,
) -> int:
    """Read the diary's calendars, store and cancel their events; returns how many were read.

    Events are stored here, not queued, and left for the caller's sweep
    (evaluate_due_events) to run the rules on once, so the scan counts the entries they
    make (row 31). One that fails to store or cancel is queued instead.
    """
    # Giving either window argument makes this a windowed fetch: no sync token is
    # sent (Google ignores timeMin/timeMax when one is) and the stored cursor is
    # left alone, so the next plain scan resumes its incremental sync.
    windowed = past_days is not None or future_days is not None
    from sqlalchemy import select

    from app.models import DiaryCalendarFilter, ScanJob
    from app.workers import tasks
    from app.workers.rules import oldest_first

    async with db_session() as db:
        job_result = await db.execute(select(ScanJob).where(ScanJob.diary_id == diary_id))
        scan_job = job_result.scalar_one_or_none()
        stored_token = scan_job.last_calendar_cursor if scan_job else None
        sync_token = None if windowed else stored_token

        # Determine calendars to scan (default: primary)
        filter_result = await db.execute(
            select(DiaryCalendarFilter).where(
                DiaryCalendarFilter.diary_id == diary_id,
                DiaryCalendarFilter.enabled.is_(True),
            )
        )
        filters = filter_result.scalars().all()
        calendar_ids = [f.google_calendar_id for f in filters] if filters else ["primary"]
        newest_first = not await oldest_first(db, diary_id)

    total_events = 0
    headers = {"Authorization": f"Bearer {access_token}"}

    for calendar_id in calendar_ids:
        time_min, time_max = _scan_window(
            past_days or DEFAULT_SCAN_PAST_DAYS, future_days or DEFAULT_SCAN_FUTURE_DAYS
        )
        raw_events, new_sync_token = await _fetch_events(
            calendar_id, sync_token, headers, time_min=time_min, time_max=time_max
        )

        # Post-filter: drop events outside the scan window (required for delta/sync-token
        # paths where timeMin/timeMax cannot be used).
        filtered_events: list[tuple[datetime, dict]] = []
        for ev in raw_events:
            if ev.get("status") == "cancelled":
                # Routed before the window filter: an incremental sync reports a
                # deleted event as id + status only, with no start to filter on.
                if ev.get("id"):
                    await _cancel(ev["id"], diary_id)
                continue
            start = ev.get("start", {})
            dt_str = start.get("dateTime") or start.get("date")
            if dt_str is None:
                continue
            if "T" in dt_str:
                # dateTime: ISO 8601 with optional timezone offset
                occurred_at = datetime.fromisoformat(dt_str.replace("Z", "+00:00"))
                if occurred_at.tzinfo is None:
                    occurred_at = occurred_at.replace(tzinfo=UTC)
            else:
                # date-only (all-day event): treat as midnight UTC on that date
                occurred_at = datetime.fromisoformat(dt_str.replace("Z", "+00:00")).replace(
                    tzinfo=UTC
                )
            if time_min <= occurred_at <= time_max:
                filtered_events.append((occurred_at, ev))

        filtered_events.sort(key=lambda pair: pair[0], reverse=newest_first)
        for occurred_at, event in filtered_events:
            total_events += 1
            try:
                await tasks._ingest_calendar_event(
                    dict(event), diary_id, diary_timezone, queue_evaluation=False
                )
            except Exception as exc:
                # Never the event's text or the error message: both can carry
                # calendar details.
                log.warning(
                    "calendar_event_store_failed",
                    event_id=event.get("id"),
                    error_class=type(exc).__name__,
                )
                tasks.ingest_calendar_event.delay(event, str(diary_id), diary_timezone)

        if new_sync_token and not windowed:
            async with db_session() as db:
                job_result = await db.execute(select(ScanJob).where(ScanJob.diary_id == diary_id))
                job = job_result.scalar_one_or_none()
                if job:
                    job.last_calendar_cursor = new_sync_token

    return total_events


async def _cancel(external_id: str, diary_id: uuid.UUID) -> None:
    """Apply a cancellation now, before the scan's sweep; queue it if that fails."""
    from app.workers import tasks

    try:
        await tasks._cancel_calendar_event(external_id, str(diary_id))
    except Exception as exc:
        log.warning(
            "calendar_event_cancel_failed",
            event_id=external_id,
            error_class=type(exc).__name__,
        )
        tasks.cancel_calendar_event.delay(external_id, str(diary_id))


async def _fetch_events(
    calendar_id: str,
    sync_token: str | None,
    headers: dict,
    max_retries: int = 3,
    time_min: datetime | None = None,
    time_max: datetime | None = None,
) -> tuple[list[dict], str | None]:
    """Fetch events with incremental sync. Returns (events, next_sync_token)."""
    url = CALENDAR_LIST_URL.format(calendarId=calendar_id)
    params: dict = {"maxResults": 250, "singleEvents": "true"}

    if sync_token:
        params["syncToken"] = sync_token
    else:
        # Full sync — bound to scan window
        assert time_min is not None and time_max is not None, (
            "_fetch_events requires time_min and time_max"
        )
        params["timeMin"] = time_min.isoformat()
        params["timeMax"] = time_max.isoformat()
        params["orderBy"] = "startTime"

    all_events: list[dict] = []
    next_sync_token = None
    rate_limit_waits = 0

    for attempt in range(max_retries):
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                while True:
                    resp = await client.get(url, headers=headers, params=params)

                    if resp.status_code == 410 and "syncToken" in params:
                        # Sync token expired. Google requires a full resync, so restart
                        # this fetch as a windowed full sync. The caller stores the fresh
                        # token it yields; returning nothing here would leave the dead
                        # token in place and every later scan would 410 again.
                        log.warning("calendar_sync_token_expired", calendar_id=calendar_id)
                        if time_min is None or time_max is None:
                            return [], None
                        all_events = []
                        params = {
                            "maxResults": 250,
                            "singleEvents": "true",
                            "timeMin": time_min.isoformat(),
                            "timeMax": time_max.isoformat(),
                            "orderBy": "startTime",
                        }
                        continue

                    if resp.status_code == 429 and rate_limit_waits < MAX_RATE_LIMIT_WAITS:
                        import asyncio

                        rate_limit_waits += 1
                        retry_after = _retry_after_seconds(resp, 2**attempt)
                        log.warning("calendar_rate_limited", retry_after=retry_after)
                        await asyncio.sleep(retry_after)
                        continue

                    resp.raise_for_status()
                    data = resp.json()
                    all_events.extend(data.get("items", []))

                    next_page = data.get("nextPageToken")
                    if next_page:
                        params["pageToken"] = next_page
                        params.pop("syncToken", None)
                    else:
                        next_sync_token = data.get("nextSyncToken")
                        break
            break
        except httpx.HTTPStatusError:
            if attempt == max_retries - 1:
                raise
            import asyncio

            await asyncio.sleep(4**attempt)

    return all_events, next_sync_token
