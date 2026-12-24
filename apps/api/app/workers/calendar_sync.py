"""Google Calendar incremental sync."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Literal
from urllib.parse import quote

import httpx
import structlog

from app.core.redact import safe_error_text
from app.services.calendar_choice import MAIN_CALENDAR
from app.workers.utils import db_session

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

log = structlog.get_logger()

CALENDAR_LIST_URL = "https://www.googleapis.com/calendar/v3/calendars/{calendarId}/events"
DEFAULT_SCAN_PAST_DAYS = 90
DEFAULT_SCAN_FUTURE_DAYS = 90
# How many 429 responses one fetch tolerates before giving up. Without a cap a
# calendar that keeps answering 429 holds the scan lock (and its heartbeat) forever.
MAX_RATE_LIMIT_WAITS = 5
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


Problem = Literal["gone", "failed"]


@dataclass(frozen=True)
class CalendarSync:
    """What one read of a diary's calendars did."""

    events: int = 0  # read, whether or not they were new
    read: frozenset[str] = frozenset()  # calendars read to the end
    gone: int = 0  # calendars Google no longer lets the owner read
    failed: int = 0  # calendars that couldn't be read this time
    # Those read whose past events wait for the name rule's choice (row 76).
    to_choose: frozenset[str] = frozenset()


def _problem(calendar_id: str, exc: Exception) -> Problem:
    """Gone: deleted, or no longer shared with the owner. A person's main calendar can't be."""
    if calendar_id != MAIN_CALENDAR and isinstance(exc, httpx.HTTPStatusError):
        if exc.response.status_code in (403, 404) and not rate_limited(exc.response):
            return "gone"
    return "failed"


def error_text(exc: Exception) -> str:
    """What a scan logs and keeps of a failure. An HTTP error's own text holds the address
    asked for, and with it the calendar's id: often an email address, maybe not the owner's."""
    if isinstance(exc, httpx.HTTPStatusError):
        return f"{type(exc).__name__}: {exc.response.status_code}"
    return safe_error_text(exc)


def token_refused(exc: Exception) -> bool:
    return isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 401


async def sync_calendar(
    diary_id: uuid.UUID,
    access_token: str,
    diary_timezone: str,
    past_days: int | None = None,
    future_days: int | None = None,
) -> CalendarSync:
    """Read the diary's calendars, store and cancel their events.

    Events are stored here, not queued, and left for the caller's sweep
    (evaluate_due_events) to run the rules on once, so the scan counts the entries they
    make (row 31). One that fails to store or cancel is queued instead.

    Each calendar has its own sync token (row 56): the main one's is
    ``scan_jobs.last_calendar_cursor``, any other's is on its filter row. Cancellations wait
    until every calendar's events are stored, so an event moved from one calendar to another
    is there to take over the entry. The tokens are saved last: if this stops halfway, the
    next scan reads the same changes again. A calendar the owner turned off meanwhile is not
    saved as read, nor is one turned off and on again: some of what was stored is gone.

    A calendar with stored events that Google was never asked about (whether they are private:
    services/private_events.py) is read whole, whatever its token. An older release stores
    such events, so this is how the app gets over a rollback by itself.

    A calendar that can't be read doesn't stop the others; what is wrong is kept on its row
    for the settings page. When none could be read, or Google refuses the owner's token,
    this raises.
    """
    # Giving either window argument makes this a windowed fetch: no sync token is
    # sent (Google ignores timeMin/timeMax when one is) and the stored tokens are
    # left alone, so the next plain scan resumes its incremental sync.
    windowed = past_days is not None or future_days is not None
    from sqlalchemy import select

    from app.models import ScanJob
    from app.services.calendar_choice import chosen_rows
    from app.workers.rules import oldest_first

    async with db_session() as db:
        job_result = await db.execute(select(ScanJob).where(ScanJob.diary_id == diary_id))
        scan_job = job_result.scalar_one_or_none()

        rows = await chosen_rows(db, diary_id)
        tokens: dict[str, str | None] = {
            row.google_calendar_id: row.sync_token for row in rows if row.enabled
        }
        if not rows or MAIN_CALENDAR in tokens:
            tokens[MAIN_CALENDAR] = scan_job.last_calendar_cursor if scan_job else None
        began_as = {row.google_calendar_id: row.updated_at for row in rows}
        waiting = {row.google_calendar_id for row in rows if row.enabled and row.choose_past}
        newest_first = not await oldest_first(db, diary_id)
        if not windowed:
            for calendar_id in await _never_asked_about(db, diary_id) & tokens.keys():
                tokens[calendar_id] = None

    total_events = 0
    headers = {"Authorization": f"Bearer {access_token}"}
    cancelled: list[tuple[str, str]] = []
    read: dict[str, str | None] = {}  # calendar -> the token for next time
    problems: dict[str, Problem] = {}
    error: Exception | None = None

    for calendar_id, stored_token in tokens.items():
        time_min, time_max = _scan_window(
            past_days or DEFAULT_SCAN_PAST_DAYS, future_days or DEFAULT_SCAN_FUTURE_DAYS
        )
        try:
            raw_events, new_sync_token = await _fetch_events(
                calendar_id,
                None if windowed else stored_token,
                headers,
                time_min=time_min,
                time_max=time_max,
            )
        except Exception as exc:
            if token_refused(exc):
                raise  # the same for every calendar
            problem = _problem(calendar_id, exc)
            problems[calendar_id] = problem
            if problem == "failed":
                error = error or exc
            # Neither the calendar's id nor the error's text, which holds it: it is often
            # an email address.
            log.warning(
                "calendar_read_failed",
                diary_id=str(diary_id),
                problem=problem,
                error_class=type(exc).__name__,
            )
            continue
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
        if stored_token is None and not windowed:
            told = {event["id"] for _, event in in_window if event.get("id")}
            await _not_in_google(diary_id, calendar_id, told, time_min, time_max)
        read[calendar_id] = new_sync_token

    for external_id, calendar_id in cancelled:
        await _cancel(external_id, diary_id, calendar_id)

    changed = await _save_outcome(diary_id, read, problems, began_as, windowed=windowed)
    if error is not None and not read:
        raise error

    # A short window may not hold the newest events there are to choose from.
    whole = (past_days or DEFAULT_SCAN_PAST_DAYS) >= DEFAULT_SCAN_PAST_DAYS
    kinds = list(problems.values())
    return CalendarSync(
        events=total_events,
        read=frozenset(read),
        gone=kinds.count("gone"),
        failed=kinds.count("failed"),
        to_choose=frozenset(waiting & read.keys() - changed) if whole else frozenset(),
    )


async def _never_asked_about(db: AsyncSession, diary_id: uuid.UUID) -> set[str]:
    """Calendars with such events among those a whole read brings."""
    from sqlalchemy import select

    from app.models import Event
    from app.services.private_events import never_asked

    time_min, time_max = _scan_window()
    found = await db.execute(
        select(Event.calendar_id)
        .where(
            Event.diary_id == diary_id,
            Event.occurred_at.between(time_min, time_max),
            never_asked(),
        )
        .distinct()
    )
    return set(found.scalars())


async def _not_in_google(
    diary_id: uuid.UUID, calendar_id: str, told: set[str], time_min: datetime, time_max: datetime
) -> None:
    """After a whole read: mark the stored events it should have brought and didn't.

    Without this they would have the calendar read whole at every scan. One in *told* that
    couldn't be stored is left as it is, and asked about again.
    """
    from sqlalchemy import func, literal, update
    from sqlalchemy.dialects.postgresql import JSONB

    from app.models import Event
    from app.services.private_events import UNKNOWN, never_asked

    async with db_session() as db:
        await db.execute(
            update(Event)
            .where(
                Event.diary_id == diary_id,
                Event.calendar_id == calendar_id,
                Event.occurred_at.between(time_min, time_max),
                never_asked(),
                func.coalesce(Event.external_id, "").not_in(told),
            )
            .values(
                payload=Event.payload.op("||", return_type=JSONB())(
                    literal({"visibility": UNKNOWN}, JSONB())
                )
            )
            .execution_options(synchronize_session=False)
        )


async def _save_outcome(
    diary_id: uuid.UUID,
    read: dict[str, str | None],
    problems: dict[str, Problem],
    began_as: dict[str, datetime],
    *,
    windowed: bool,
) -> set[str]:
    """Keep each calendar's new token, when it was read and what went wrong.

    Returns those the owner has saved a choice about since the scan began, when their rows
    were last changed at *began_as*. Their next scan reads them whole.
    """
    from sqlalchemy import select, update

    from app.models import DiaryCalendarFilter, ScanJob
    from app.services.calendar_choice import forget_turned_off

    now = datetime.now(tz=UTC)
    async with db_session() as db:
        # Held, so a choice saved right now waits for this, or is seen here.
        held = await db.execute(
            select(DiaryCalendarFilter.google_calendar_id, DiaryCalendarFilter.updated_at)
            .where(DiaryCalendarFilter.diary_id == diary_id)
            .order_by(DiaryCalendarFilter.id)
            .with_for_update(key_share=True)
        )
        now_is = {calendar_id: updated_at for calendar_id, updated_at in held}
        changed = {id_ for id_ in read if now_is.get(id_) != began_as.get(id_)}
        for calendar_id in [*read, *problems]:
            values: dict[str, object] = {"problem": problems.get(calendar_id)}
            token = read.get(calendar_id)
            if calendar_id in read and calendar_id not in changed and not windowed:
                values["last_read_at"] = now
                if token and calendar_id == MAIN_CALENDAR:
                    await db.execute(
                        update(ScanJob)
                        .where(ScanJob.diary_id == diary_id)
                        .values(last_calendar_cursor=token)
                    )
                elif token:
                    values["sync_token"] = token
            await db.execute(
                update(DiaryCalendarFilter)
                .where(
                    DiaryCalendarFilter.diary_id == diary_id,
                    DiaryCalendarFilter.google_calendar_id == calendar_id,
                    # One turned off meanwhile has no problem to show.
                    DiaryCalendarFilter.enabled.is_(True),
                )
                .values(**values)
            )
        await forget_turned_off(db, diary_id)
    return changed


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
    # Deleted events too, also in a full read: one deleted while we had no token would
    # otherwise stay stored for ever.
    params: dict = {"maxResults": 250, "singleEvents": "true", "showDeleted": "true"}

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
                            "showDeleted": "true",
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
