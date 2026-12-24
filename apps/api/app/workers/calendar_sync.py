"""Google Calendar incremental sync."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from urllib.parse import quote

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
# Google's own name for a person's main calendar, whichever account is connected.
MAIN_CALENDAR = "primary"
# "Errors can return either 403 or 429": https://developers.google.com/workspace/calendar/api/guides/errors
_RATE_LIMIT_REASONS = frozenset({"rateLimitExceeded", "userRateLimitExceeded", "quotaExceeded"})


def events_url(calendar_id: str) -> str:
    """The calendar's events. Its id can hold "#" and "/" ("...#holiday@group...")."""
    return CALENDAR_LIST_URL.format(calendarId=quote(calendar_id, safe=""))


def rate_limited(resp: httpx.Response) -> bool:
    """Google asks us to slow down: a 429, or a 403 that gives that as its reason."""
    if resp.status_code != 403:
        return resp.status_code == 429
    try:
        errors = resp.json()["error"]["errors"]
        return any(error.get("reason") in _RATE_LIMIT_REASONS for error in errors)
    except (ValueError, KeyError, TypeError, AttributeError):
        return False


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

    Each calendar has its own sync token (row 56): the main one's is
    ``scan_jobs.last_calendar_cursor``, any other's is on its filter row. Cancellations wait
    until every calendar's events are stored, so an event moved from one calendar to another
    is there to take over the entry. The tokens are saved last: if this stops halfway, the
    next scan reads the same changes again.
    """
    # Giving either window argument makes this a windowed fetch: no sync token is
    # sent (Google ignores timeMin/timeMax when one is) and the stored tokens are
    # left alone, so the next plain scan resumes its incremental sync.
    windowed = past_days is not None or future_days is not None
    from sqlalchemy import select

    from app.models import DiaryCalendarFilter, ScanJob
    from app.workers.rules import oldest_first

    async with db_session() as db:
        job_result = await db.execute(select(ScanJob).where(ScanJob.diary_id == diary_id))
        scan_job = job_result.scalar_one_or_none()

        # Determine calendars to scan (default: the main one)
        filter_result = await db.execute(
            select(DiaryCalendarFilter)
            .where(
                DiaryCalendarFilter.diary_id == diary_id,
                DiaryCalendarFilter.enabled.is_(True),
            )
            .order_by(DiaryCalendarFilter.created_at, DiaryCalendarFilter.id)
        )
        filters = filter_result.scalars().all()
        tokens: dict[str, str | None] = {f.google_calendar_id: f.sync_token for f in filters}
        if not filters or tokens.pop(MAIN_CALENDAR, False) is not False:
            # The main one is always read first.
            tokens = {MAIN_CALENDAR: scan_job.last_calendar_cursor if scan_job else None, **tokens}
        newest_first = not await oldest_first(db, diary_id)

    total_events = 0
    headers = {"Authorization": f"Bearer {access_token}"}
    cancelled: list[tuple[str, str]] = []
    new_tokens: dict[str, str] = {}

    for calendar_id, stored_token in tokens.items():
        time_min, time_max = _scan_window(
            past_days or DEFAULT_SCAN_PAST_DAYS, future_days or DEFAULT_SCAN_FUTURE_DAYS
        )
        raw_events, new_sync_token = await _fetch_events(
            calendar_id,
            None if windowed else stored_token,
            headers,
            time_min=time_min,
            time_max=time_max,
        )
        # Taken before the window filter: an incremental sync reports a deleted event as id +
        # status only, with no start to filter on.
        cancelled += [
            (ev["id"], calendar_id)
            for ev in raw_events
            if ev.get("status") == "cancelled" and ev.get("id")
        ]
        in_window = _in_window(raw_events, time_min, time_max)
        in_window.sort(key=lambda pair: pair[0], reverse=newest_first)
        for _, event in in_window:
            total_events += 1
            await _store(event, diary_id, diary_timezone, calendar_id)
        if new_sync_token and not windowed:
            new_tokens[calendar_id] = new_sync_token

    for external_id, calendar_id in cancelled:
        await _cancel(external_id, diary_id, calendar_id)

    if new_tokens:
        async with db_session() as db:
            await _save_tokens(db, diary_id, new_tokens)

    return total_events


async def _save_tokens(db, diary_id: uuid.UUID, tokens: dict[str, str]) -> None:
    from sqlalchemy import update

    from app.models import DiaryCalendarFilter, ScanJob

    for calendar_id, token in tokens.items():
        if calendar_id == MAIN_CALENDAR:
            await db.execute(
                update(ScanJob)
                .where(ScanJob.diary_id == diary_id)
                .values(last_calendar_cursor=token)
            )
        else:
            await db.execute(
                update(DiaryCalendarFilter)
                .where(
                    DiaryCalendarFilter.diary_id == diary_id,
                    DiaryCalendarFilter.google_calendar_id == calendar_id,
                )
                .values(sync_token=token)
            )


def _in_window(
    raw_events: list[dict], time_min: datetime, time_max: datetime
) -> list[tuple[datetime, dict]]:
    """(start, event) of the live events that start in the window. A delta can't be asked for
    a window (timeMin/timeMax don't go with a sync token), so it is cut here."""
    kept: list[tuple[datetime, dict]] = []
    for ev in raw_events:
        if ev.get("status") == "cancelled":
            continue
        start = ev.get("start", {})
        dt_str = start.get("dateTime") or start.get("date")
        if dt_str is None:
            continue
        occurred_at = datetime.fromisoformat(dt_str.replace("Z", "+00:00"))
        if "T" not in dt_str or occurred_at.tzinfo is None:
            # An all-day event ("date"): midnight UTC on that date.
            occurred_at = occurred_at.replace(tzinfo=UTC)
        if time_min <= occurred_at <= time_max:
            kept.append((occurred_at, ev))
    return kept


async def _store(event: dict, diary_id: uuid.UUID, diary_timezone: str, calendar_id: str) -> None:
    """Store one event now, before the scan's sweep; queue it if that fails."""
    from app.workers import tasks

    try:
        await tasks._ingest_calendar_event(
            dict(event), diary_id, diary_timezone, calendar_id=calendar_id, queue_evaluation=False
        )
    except Exception as exc:
        # Never the event's text or the error message: both can carry
        # calendar details.
        log.warning(
            "calendar_event_store_failed",
            event_id=event.get("id"),
            error_class=type(exc).__name__,
        )
        tasks.ingest_calendar_event.delay(
            event, str(diary_id), diary_timezone, calendar_id=calendar_id
        )


async def _cancel(external_id: str, diary_id: uuid.UUID, calendar_id: str) -> None:
    """Apply a cancellation now, before the scan's sweep; queue it if that fails."""
    from app.workers import tasks

    try:
        await tasks._cancel_calendar_event(external_id, str(diary_id), calendar_id=calendar_id)
    except Exception as exc:
        log.warning(
            "calendar_event_cancel_failed",
            event_id=external_id,
            error_class=type(exc).__name__,
        )
        tasks.cancel_calendar_event.delay(external_id, str(diary_id), calendar_id=calendar_id)


async def _fetch_events(
    calendar_id: str,
    sync_token: str | None,
    headers: dict,
    max_retries: int = 3,
    time_min: datetime | None = None,
    time_max: datetime | None = None,
) -> tuple[list[dict], str | None]:
    """Fetch events with incremental sync. Returns (events, next_sync_token)."""
    url = events_url(calendar_id)
    params: dict = {"maxResults": 250, "singleEvents": "true"}

    if sync_token:
        params["syncToken"] = sync_token
    else:
        # Full sync — bound to scan window
        assert time_min is not None and time_max is not None, "_fetch_events requires time_min and time_max"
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

                    if resp.status_code in (400, 410) and "syncToken" in params:
                        # 410: the sync token expired. 400: it isn't this calendar's (another
                        # Google account was connected). Either way a full resync, so restart
                        # this fetch as a windowed full sync. The caller stores the fresh
                        # token it yields; returning nothing here would leave the dead
                        # token in place and every later scan would be refused again.
                        # The calendar's id is not logged: it is often an email address.
                        log.warning("calendar_sync_token_expired", status=resp.status_code)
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

                    if rate_limited(resp) and rate_limit_waits < MAX_RATE_LIMIT_WAITS:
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
