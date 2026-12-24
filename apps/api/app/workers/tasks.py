"""Main Celery tasks: scan_diary, ingest_calendar_event, evaluate_rules_for_event, generate_entry_draft."""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Literal, NamedTuple

import structlog

from app.core.redact import safe_error_text
from app.workers.celery_app import celery_app
from app.workers.utils import run_sync

if TYPE_CHECKING:
    from sqlalchemy import ColumnElement, UnaryExpression
    from sqlalchemy.ext.asyncio import AsyncSession

log = structlog.get_logger()

# ---------------------------------------------------------------------------
# Ping — confirms Celery pipeline works
# ---------------------------------------------------------------------------


@celery_app.task(name="app.workers.tasks.ping")
def ping() -> str:
    return "pong"


# ---------------------------------------------------------------------------
# scan_diary
# ---------------------------------------------------------------------------


@celery_app.task(
    name="app.workers.tasks.scan_diary",
    bind=True,
)
def scan_diary(
    self,
    diary_id: str,
    past_days: int | None = None,
    future_days: int | None = None,
    triggered_by: str = "beat",
) -> None:
    run_sync(
        _scan_diary(
            diary_id, past_days=past_days, future_days=future_days, triggered_by=triggered_by
        )
    )


def scan_backoff_seconds(failures: int, interval_minutes: int) -> int:
    """Wait after a failed calendar scan: doubles per failure, never beyond the scan interval."""
    return min(60 * 2**failures, interval_minutes * 60)


_CALENDAR_DISCONNECTED = {
    "source": "google_calendar",
    "error_class": "calendar_disconnected",
    "message": "Google Calendar is disconnected. Reconnect it to keep your diary up to date.",
    "retried_count": 0,
}
_CALENDAR_UNAVAILABLE = {
    "source": "google_calendar",
    "error_class": "calendar_unavailable",
    "message": "Couldn't reach Google Calendar. We'll try again at the next scan.",
    "retried_count": 0,
}
# People in the diary can read these, so they never name a calendar: the owner's settings do.
_ONE_CALENDAR_FAILED = {
    "source": "google_calendar",
    "error_class": "one_calendar_failed",
    "message": "Couldn't read one of the calendars. We'll try again at the next scan.",
    "retried_count": 0,
}
_CALENDAR_GONE = {
    "source": "google_calendar",
    "error_class": "calendar_gone",
    "message": "One of the calendars was deleted or is no longer shared with the diary's "
    "owner. The owner can untick it in the diary's settings.",
    "retried_count": 0,
}
# Problems that trying again sooner won't fix.
_WAITS_FOR_THE_OWNER = frozenset({"calendar_disconnected", "calendar_gone"})
# While one of several calendars fails, the choice of past events waits this many scans for
# it: the newest may be there (row 76).
_WAIT_FOR_A_CALENDAR_SCANS = 2


async def _scan_diary(
    diary_id_str: str,
    past_days: int | None = None,
    future_days: int | None = None,
    triggered_by: str = "beat",
) -> None:
    import asyncio

    from sqlalchemy import select

    from app.core.dependencies import get_redis
    from app.models import Diary, OAuthToken, ScanJob, ScanRun, User
    from app.services.calendar_connection import calendar_state
    from app.services.read_only import is_diary_read_only
    from app.workers import name_picks, twins
    from app.workers.calendar_sync import CalendarSync, error_text, sync_calendar
    from app.workers.token_refresh import ensure_fresh_access_token
    from app.workers.utils import db_session

    diary_id = uuid.UUID(diary_id_str)
    r = get_redis()
    lock_key = f"scan_lock:{diary_id}"

    # Acquire Redis scan lock (30-min TTL + heartbeat)
    acquired = await r.set(lock_key, "1", nx=True, ex=1800)
    if not acquired:
        log.info("scan_skipped_locked", diary_id=diary_id_str)
        return

    heartbeat_task = asyncio.create_task(_heartbeat(r, lock_key))

    scan_run_id = None
    try:
        async with db_session() as db:
            result = await db.execute(
                select(Diary).where(Diary.id == diary_id, Diary.deleted_at.is_(None))
            )
            diary = result.scalar_one_or_none()
            if diary is None:
                return
            # The switch in settings is "Auto-scan": a scan the owner asks for still runs.
            if not diary.scan_enabled and triggered_by != "manual":
                return

            if await is_diary_read_only(db, diary):
                log.info("diary_read_only_skip", diary_id=diary_id_str, where="scan")
                return

            owner_deleted_at = (
                await db.execute(select(User.deleted_at).where(User.id == diary.owner_user_id))
            ).scalar_one_or_none()
            if owner_deleted_at is not None:
                log.info("scan_skipped_owner_deleted", diary_id=diary_id_str)
                return

            job_result = await db.execute(select(ScanJob).where(ScanJob.diary_id == diary_id))
            scan_job = job_result.scalar_one_or_none()
            if scan_job is None:
                return

            now = datetime.now(tz=UTC)
            if scan_job.next_scan_after and scan_job.next_scan_after.replace(tzinfo=UTC) > now:
                return

            # Open scan run
            scan_run = ScanRun(
                diary_id=diary_id,
                triggered_by=triggered_by,
                started_at=now,
                status="running",
            )
            db.add(scan_run)
            await db.flush()
            scan_run_id = scan_run.id
            scan_job.last_scan_started_at = now
            failures_in_a_row = scan_job.consecutive_failures

            # Get OAuth token
            token_result = await db.execute(
                select(OAuthToken).where(
                    OAuthToken.user_id == diary.owner_user_id,
                    OAuthToken.provider == "google",
                )
            )
            oauth_token = token_result.scalar_one_or_none()

        errors = []
        sync = CalendarSync()
        # The name rule chooses past events below. They must all be stored by then, so a
        # rule that starts waiting during the read is left to its look-back.
        choosing = await name_picks.name_rule_waiting(diary_id)

        # Calendar sync. An owner who never connected Google has nothing to
        # scan and is not warned; a connection that exists but cannot be read
        # is always reported, never skipped silently (C-18).
        connection = calendar_state(oauth_token)
        if connection == "lost":
            errors.append(dict(_CALENDAR_DISCONNECTED))
        elif connection == "connected":
            try:
                async with db_session() as db:
                    token_result = await db.execute(
                        select(OAuthToken).where(
                            OAuthToken.user_id == diary.owner_user_id,
                            OAuthToken.provider == "google",
                        )
                    )
                    oauth_token_fresh = token_result.scalar_one_or_none()
                    if oauth_token_fresh is None:
                        # Disconnected while the scan ran.
                        access_token = None
                        grant_gone = True
                    else:
                        access_token = await ensure_fresh_access_token(oauth_token_fresh, db)
                        grant_gone = oauth_token_fresh.revoked_at is not None

                if access_token:
                    kwargs = {}
                    if past_days is not None:
                        kwargs["past_days"] = past_days
                    if future_days is not None:
                        kwargs["future_days"] = future_days
                    sync = await sync_calendar(
                        diary_id=diary_id,
                        access_token=access_token,
                        diary_timezone=diary.timezone,
                        **kwargs,
                    )
                    if sync.failed:
                        errors.append(dict(_ONE_CALENDAR_FAILED))
                    if sync.gone:
                        errors.append(dict(_CALENDAR_GONE))
                elif grant_gone:
                    errors.append(dict(_CALENDAR_DISCONNECTED))
                else:
                    errors.append(dict(_CALENDAR_UNAVAILABLE))
            except Exception as e:
                log.error("calendar_sync_error", diary_id=diary_id_str, error=error_text(e))
                errors.append(
                    {
                        "source": "google_calendar",
                        "error_class": type(e).__name__,
                        "message": "Couldn't read Google Calendar. We'll try again at the next scan.",
                        "detail": error_text(e),
                        "retried_count": 0,
                    }
                )

        # Events stored while still in the future get their rules run once
        # they are over. Independent of the calendar sync succeeding.
        entry_ids: set[uuid.UUID] = set()
        try:
            entry_ids = await evaluate_due_events(diary_id)
            if not sync.failed or failures_in_a_row >= _WAIT_FOR_A_CALENDAR_SCANS:
                # Run before the name rule chooses: what they take uses none of its spots.
                await name_picks.pick_for_own_rules(diary_id, sync.to_choose)
                entry_ids |= (await name_picks.run_past_picks(diary_id)).entry_ids
                if choosing:
                    await name_picks.pick_past_matches(diary_id, synced=bool(sync.read))
                await name_picks.pick_from_new_calendars(diary_id, sync.to_choose)
            entry_ids |= (await name_picks.run_past_picks(diary_id)).entry_ids
        except Exception as e:
            log.error("evaluate_due_events_error", diary_id=diary_id_str, error=e)
            errors.append(
                {
                    "source": "rules",
                    "error_class": type(e).__name__,
                    "message": "Couldn't check your rules against new events. "
                    "We'll try again at the next scan.",
                    "detail": safe_error_text(e),
                    "retried_count": 0,
                }
            )

        # Duplicate drafts of one happening, made before copies were recognised (row 101).
        # Housekeeping: a failure is logged and tried again at the next scan, not shown.
        try:
            entry_ids -= await twins.merge_twin_drafts(diary_id)
        except Exception as e:
            log.warning(
                "merge_twin_drafts_failed", diary_id=diary_id_str, error_class=type(e).__name__
            )

        # Only a calendar error that may clear on its own is a failure to retry
        # sooner; a disconnected or deleted calendar waits for the person (the
        # normal interval) and a rules error is not about the calendar.
        calendar_errors = [e for e in errors if e["source"] == "google_calendar"]
        transient = [e for e in calendar_errors if e["error_class"] not in _WAITS_FOR_THE_OWNER]
        disconnected = any(e["error_class"] == "calendar_disconnected" for e in calendar_errors)

        # Close scan run
        async with db_session() as db:
            run_result = await db.execute(select(ScanRun).where(ScanRun.id == scan_run_id))
            scan_run_update = run_result.scalar_one()
            job_result = await db.execute(select(ScanJob).where(ScanJob.diary_id == diary_id))
            scan_job_update = job_result.scalar_one()

            completed = datetime.now(tz=UTC)
            scan_run_update.completed_at = completed
            scan_run_update.events_calendar = sync.events
            scan_run_update.entries_created = len(entry_ids)
            scan_run_update.errors = errors if errors else None
            scan_run_update.status = "partial" if errors else "success"

            scan_job_update.last_scan_completed_at = completed
            scan_job_update.last_scan_status = scan_run_update.status
            from datetime import timedelta

            failures_before = scan_job_update.consecutive_failures
            if transient:
                for err in transient:
                    err["retried_count"] = failures_before
                scan_run_update.errors = errors
                scan_job_update.consecutive_failures = failures_before + 1
                scan_job_update.next_scan_after = completed + timedelta(
                    seconds=scan_backoff_seconds(
                        scan_job_update.consecutive_failures, diary.scan_interval_minutes
                    )
                )
            else:
                if not disconnected:
                    scan_job_update.consecutive_failures = 0
                scan_job_update.next_scan_after = completed + timedelta(
                    minutes=diary.scan_interval_minutes
                )

    except Exception as e:
        log.error("scan_diary_error", diary_id=diary_id_str, error=e)
        async with db_session() as db:
            # Close any open ScanRun so no zombie rows remain
            if scan_run_id is not None:
                try:
                    run_result = await db.execute(select(ScanRun).where(ScanRun.id == scan_run_id))
                    open_run = run_result.scalar_one_or_none()
                    if open_run and open_run.status == "running":
                        open_run.status = "failed"
                        open_run.completed_at = datetime.now(tz=UTC)
                        open_run.errors = [
                            {
                                "source": "scan_diary",
                                "error_class": type(e).__name__,
                                "message": "The scan stopped unexpectedly. "
                                "It will run again later.",
                                "detail": safe_error_text(e),
                            }
                        ]
                except Exception:
                    pass  # best-effort: don't mask the original exception

            job_result = await db.execute(select(ScanJob).where(ScanJob.diary_id == diary_id))
            scan_job_update = job_result.scalar_one_or_none()
            if scan_job_update:
                scan_job_update.consecutive_failures += 1
                failures = scan_job_update.consecutive_failures
                from datetime import timedelta

                backoff = min(60 * (2**failures), 86400)
                scan_job_update.next_scan_after = datetime.now(tz=UTC) + timedelta(seconds=backoff)
        raise
    finally:
        heartbeat_task.cancel()
        await r.delete(lock_key)


async def _heartbeat(r, lock_key: str) -> None:
    import asyncio

    while True:
        await asyncio.sleep(300)  # renew every 5 minutes
        await r.expire(lock_key, 1800)


# ---------------------------------------------------------------------------
# ingest_calendar_event
# ---------------------------------------------------------------------------


@celery_app.task(name="app.workers.tasks.ingest_calendar_event", bind=True, max_retries=3)
def ingest_calendar_event(
    self, event_data: dict, diary_id: str, diary_timezone: str, calendar_id: str = "primary"
) -> str | None:
    """Upsert a single calendar event; return its event id string, or None."""
    return run_sync(
        _ingest_calendar_event(
            event_data, uuid.UUID(diary_id), diary_timezone, calendar_id=calendar_id
        )
    )


async def _ingest_calendar_event(
    event_data: dict,
    diary_id: uuid.UUID,
    diary_timezone: str,
    *,
    calendar_id: str = "primary",
    queue_evaluation: bool = True,
) -> str | None:
    """Ingest one Google Calendar event; store with entry_id=NULL.

    Each calendar's copy of a meeting is its own row (row 56): it is compared only with what
    that calendar said before, so two copies that differ never look like an edit. Which one
    speaks for the happening is decided where it is read (twins.collapse).

    Returns the event's UUID string, or None if nothing was stored: the date could not be
    parsed, or it is new and its calendar is turned off.
    A new event that is already over has its rule evaluation queued, unless
    *queue_evaluation* is False: backfill runs sweep_due_events itself, in
    process, so it can count the entries.
    """
    from sqlalchemy import select

    from app.models import Event
    from app.services.calendar_choice import is_turned_off
    from app.services.private_events import is_private, is_unread
    from app.workers.event_changes import event_edit_changes
    from app.workers.tz_utils import google_event_times, google_event_to_entry_date
    from app.workers.utils import db_session

    external_id = event_data.get("id", "")
    source = "google_calendar"

    entry_date, entry_end_date = google_event_to_entry_date(event_data, diary_timezone)
    if entry_date is None:
        return None

    # Strip injection markers from user-controlled fields
    for field in ("summary", "description", "location"):
        if field in event_data:
            event_data[field] = _strip_injection(str(event_data.get(field, "")))

    payload = {
        "summary": event_data.get("summary", ""),
        "description": event_data.get("description", ""),
        "location": event_data.get("location", ""),
        "start": event_data.get("start", {}),
        "end": event_data.get("end", {}),
        "status": event_data.get("status", ""),
        "visibility": event_data.get("visibility") or "default",  # Google leaves "default" out
        "recurringEventId": event_data.get("recurringEventId"),
        # Google's id for one meeting in every calendar it is in: tells copies apart (row 101).
        "iCalUID": event_data.get("iCalUID"),
        "attendees": _build_attendees(event_data.get("attendees")),
    }

    # All-day events get times too (local midnight to local midnight): without
    # them "has it ended" cannot be answered.
    occurred_at, ends_at = google_event_times(event_data, diary_timezone)

    async with db_session() as db:
        existing_result = await db.execute(
            select(Event).where(
                Event.diary_id == diary_id,
                Event.source == source,
                Event.calendar_id == calendar_id,
                Event.external_id == external_id,
            )
        )
        event = existing_result.scalar_one_or_none()
        is_new = event is None
        entry_to_redraft: uuid.UUID | None = None
        edit_redraft: tuple[uuid.UUID, list[str]] | None = None
        if event is not None:
            changed = event_edit_changes(event.payload, payload)
            if is_private(event.payload) and not is_private(payload) and event.entry_id is None:
                event.rules_evaluated_at = None  # no longer private: the rules may have it
            told_now = is_unread(event) and not is_private(payload)
            event.payload = payload
            event.occurred_at = occurred_at
            event.ends_at = ends_at
            if not _has_ended(ends_at):
                # Moved to a time that has not passed. A draft only the AI has
                # written was about something that has not happened yet, so it
                # goes; anything a person edited or published stays as it is.
                entry_to_redraft = await _release_from_untouched_draft(db, event)
                if event.entry_id is None:
                    event.rules_evaluated_at = None  # evaluate after the new end
            if (
                changed
                and _has_ended(ends_at)
                and entry_to_redraft is None
                and event.entry_id is not None
            ):
                # Row 33: the title, place, notes or guests of an event that has happened
                # changed. A draft catches up; the drafting code keeps a parent's own text
                # and makes it a suggestion. A move to the future is the move rule's alone.
                if await _edit_should_redraft(db, event.entry_id, private=is_private(payload)):
                    edit_redraft = (event.entry_id, changed)
            if (
                told_now
                and edit_redraft is None
                and entry_to_redraft is None
                and event.entry_id is not None
                and await _first_draft_waited(db, event.entry_id)
            ):
                edit_redraft = (event.entry_id, ["visibility"])
        else:
            if await is_turned_off(db, diary_id, calendar_id):
                return None  # unticked while it was being read (row 76)
            event = Event(
                diary_id=diary_id,
                entry_id=None,
                source=source,
                calendar_id=calendar_id,
                external_id=external_id,
                occurred_at=occurred_at,
                ends_at=ends_at,
                payload=payload,
            )
            db.add(event)
            await db.flush()
        event_id = event.id
        # Rules run once, and only after the event is over. A new event that
        # is already over is evaluated now; anything else waits for the sweep
        # in the scan that follows its end (evaluate_due_events).
        due = queue_evaluation and is_new and _has_ended(ends_at)

    if entry_to_redraft is not None:
        try:
            await queue_redraft(entry_to_redraft)
        except Exception:
            log.exception("reschedule_redraft_queue_failed", entry_id=str(entry_to_redraft))

    if edit_redraft is not None:
        edited_entry_id, changed_fields = edit_redraft
        try:
            await queue_redraft(edited_entry_id)
        except Exception:
            log.exception("edit_redraft_queue_failed", entry_id=str(edited_entry_id))
        else:
            # Field names only: the event text can carry family details.
            log.info(
                "event_edit_redraft_queued",
                entry_id=str(edited_entry_id),
                event_id=str(event_id),
                changed=changed_fields,
            )

    if due:
        # Best-effort: a broker hiccup must not undo a successful ingest. The
        # next scan's sweep queues it again.
        try:
            evaluate_rules_for_event.delay(str(event_id), str(diary_id))
        except Exception:
            log.exception(
                "failed_to_queue_rule_evaluation", event_id=str(event_id), diary_id=str(diary_id)
            )
    return str(event_id)


# ---------------------------------------------------------------------------
# cancel_calendar_event
# ---------------------------------------------------------------------------


@celery_app.task(name="app.workers.tasks.cancel_calendar_event", bind=True, max_retries=3)
def cancel_calendar_event(
    self, external_id: str, diary_id: str, calendar_id: str = "primary"
) -> None:
    """Apply a cancellation reported by Google Calendar."""
    try:
        run_sync(_cancel_calendar_event(external_id, diary_id, calendar_id=calendar_id))
    except Exception as exc:
        raise self.retry(exc=exc)


async def _cancel_calendar_event(
    external_id: str, diary_id: str, *, calendar_id: str = "primary"
) -> None:
    """Remove a cancelled event; its entry follows only if nobody has touched it.

    Google also reports this when an event is moved to another calendar. Its copy there takes
    over the entry first, so the entry has an event and the copy makes no second one.
    """
    from sqlalchemy import select

    from app.models import Event
    from app.workers import twins
    from app.workers.event_changes import release_event_from_entry
    from app.workers.utils import db_session

    this_copy = (
        Event.diary_id == uuid.UUID(diary_id),
        Event.source == "google_calendar",
        Event.calendar_id == calendar_id,
        Event.external_id == external_id,
    )
    async with db_session() as db:
        # The happening before the event, the order rule evaluation locks in.
        occurred_at = (
            await db.execute(select(Event.occurred_at).where(*this_copy))
        ).scalar_one_or_none()
        await twins.lock_happening(db, uuid.UUID(diary_id), occurred_at)
        event = (
            await db.execute(select(Event).where(*this_copy).with_for_update())
        ).scalar_one_or_none()
        if event is None:
            return  # never stored, or already removed
        if event.entry_id is not None:
            await twins.join_copies(db, event, event.entry_id)
        entry_to_redraft = await release_event_from_entry(db, event, photos_count_as_touched=True)
        await db.delete(event)

    # The session has committed; only now can a worker see the change.
    if entry_to_redraft is not None:
        try:
            await queue_redraft(entry_to_redraft)
        except Exception:
            log.exception("cancel_event_redraft_queue_failed", entry_id=str(entry_to_redraft))


async def _release_from_untouched_draft(db, event) -> uuid.UUID | None:
    """Detach *event* from its entry if that entry is an untouched rule-created draft.

    A draft the parent has added photos to is kept: the event is still detached, so
    it gets its own entry at its new time, but the old entry and its photos stay.

    Returns the id of an entry that needs redrafting, as release_event_from_entry does.
    """
    from sqlalchemy import select

    from app.models import Entry
    from app.workers.event_changes import is_untouched_rule_draft, release_event_from_entry

    if event.entry_id is None:
        return None
    entry = (await db.execute(select(Entry).where(Entry.id == event.entry_id))).scalar_one_or_none()
    if entry is None or not is_untouched_rule_draft(entry):
        return None
    return await release_event_from_entry(db, event, photos_count_as_touched=True)


async def _edit_should_redraft(db, entry_id: uuid.UUID, *, private: bool) -> bool:
    """True when an edited event's entry is a live draft whose diary owner is active.

    Only an entry the AI has already drafted successfully: that is what makes a
    background redraft free (generate_draft_for_entry). Any other redraft would
    spend one of the owner's monthly drafts, and an edit must never do that.
    Nor when the event is now *private* and a rule, not a person, made the entry.
    """
    from sqlalchemy import select

    from app.core.auth import deletion_state
    from app.models import Diary, Entry, LLMGeneration, User

    row = (
        await db.execute(
            select(Entry, User)
            .join(Diary, Diary.id == Entry.diary_id)
            .join(User, User.id == Diary.owner_user_id)
            .where(Entry.id == entry_id)
        )
    ).one_or_none()
    if row is None:
        return False
    entry, owner = row
    if entry.status != "draft" or entry.deleted_at is not None:
        return False
    if private and entry.creation_source == "rule":
        return False
    if deletion_state(owner) != "active":
        return False
    drafted = (
        await db.execute(
            select(LLMGeneration.id)
            .where(LLMGeneration.entry_id == entry_id, LLMGeneration.status == "success")
            .limit(1)
        )
    ).first()
    return drafted is not None


async def _first_draft_waited(db, entry_id: uuid.UUID) -> bool:
    """True for a rule's draft that got the plain list of events because Google hadn't told
    yet whether they are private (llm._generate_draft): nothing else leaves no try behind."""
    from sqlalchemy import exists, select

    from app.models import Entry, LLMGeneration

    return bool(
        await db.scalar(
            select(
                exists().where(
                    Entry.id == entry_id,
                    Entry.status == "draft",
                    Entry.deleted_at.is_(None),
                    Entry.creation_source == "rule",
                    Entry.body_source == "fallback",
                    ~exists().where(LLMGeneration.entry_id == Entry.id),
                )
            )
        )
    )


def _has_ended(ends_at: datetime | None) -> bool:
    """An event with no known end counts as over."""
    return ends_at is None or ends_at <= datetime.now(tz=UTC)


def _event_in_dates(start: datetime, end: datetime) -> ColumnElement[bool]:
    """The event happened, at least in part, in [start, end).

    One that only touches the dates (it ends exactly at *start*) did not. One
    that starts exactly at *start* did, even with no end or no length. With no
    start, the end decides; with neither, it is in no dates.
    """
    from sqlalchemy import and_, or_

    from app.models import Event

    return or_(
        and_(Event.occurred_at < end, or_(Event.ends_at > start, Event.occurred_at >= start)),
        and_(Event.occurred_at.is_(None), Event.ends_at > start, Event.ends_at <= end),
    )


async def _event_order(db: AsyncSession, diary_id: uuid.UUID) -> UnaryExpression:
    """Order by the event's start, as the diary handles its events; no start goes last."""
    from app.models import Event
    from app.workers.rules import oldest_first

    by_start = (
        Event.occurred_at.asc() if await oldest_first(db, diary_id) else Event.occurred_at.desc()
    )
    return by_start.nulls_last()


async def evaluate_due_events(
    diary_id: uuid.UUID, *, name_dates: tuple[datetime, datetime] | None = None
) -> set[uuid.UUID]:
    """sweep_due_events, for callers that leave its failures to the next scan."""
    made, _ = await sweep_due_events(diary_id, name_dates=name_dates)
    return made


async def sweep_due_events(
    diary_id: uuid.UUID, *, name_dates: tuple[datetime, datetime] | None = None
) -> tuple[set[uuid.UUID], set[uuid.UUID]]:
    """Run the rules, in process, for stored events that are over and not yet evaluated.

    In the diary's order (_event_order). The limits on past events are lifted for events in
    *name_dates* (_event_in_dates): the owner asked for those days.

    Returns the distinct ids of the entries this sweep created, and the events
    that failed. An event that joined an entry which already existed (a
    recurring series, a spanning day) is not counted. An event whose evaluation
    fails is logged and skipped; its rules_evaluated_at stays NULL, so the next
    scan tries it again, with the name rule's limit on.
    """
    from sqlalchemy import false, func, or_, select

    from app.models import Event
    from app.services.calendar_choice import turned_on
    from app.services.private_events import is_read
    from app.workers.utils import db_session

    lift = _event_in_dates(*name_dates) if name_dates is not None else false()
    async with db_session() as db:
        # The database clock, as Entry.created_at uses: this transaction starts
        # before any evaluation below, so every entry they create is at or after it.
        sweep_started = (await db.execute(select(func.now()))).scalar_one()
        result = await db.execute(
            select(Event.id, lift)
            .where(
                Event.diary_id == diary_id,
                Event.entry_id.is_(None),
                Event.rules_evaluated_at.is_(None),
                or_(Event.ends_at.is_(None), Event.ends_at <= func.now()),
                turned_on(),
                is_read(),
            )
            .order_by(await _event_order(db, diary_id), Event.id)
        )
        evaluations: list[tuple[uuid.UUID, dict]] = [
            (event_id, {"lift_past_limits": True} if lifted else {})
            for event_id, lifted in result.all()
        ]
    return await _evaluate_events(
        diary_id, evaluations, sweep_started, failure_log="evaluate_due_event_failed"
    )


class NameRuleRun(NamedTuple):
    entry_ids: set[uuid.UUID]  # entries created, counted as evaluate_due_events does
    failed: set[uuid.UUID]  # events it could not be run on; running it again tries them again


class NameRuleIncomplete(Exception):
    """The look-back could not be run on some events."""


class ScanRunning(Exception):
    """A scan or backfill of this diary is running."""


async def run_name_rule(diary_id: uuid.UUID, start: datetime, end: datetime) -> NameRuleRun:
    """For a backfill: run the name rule alone, without its limits, over events already checked.

    In the diary's order (_event_order), over events in the dates
    (_event_in_dates) that are over and have no entry (one in the trash still
    counts as an entry). Events never checked are left for the next scan, which
    gives every rule its turn.

    An event it fails on is logged and skipped. No scan tries that event again,
    so the caller must act on the failures it returns.
    """
    from sqlalchemy import func, or_, select

    from app.models import AutoCreationRule, Diary, Event
    from app.services.calendar_choice import turned_on
    from app.workers.utils import db_session

    async with db_session() as db:
        rule_id = (
            await db.execute(
                select(AutoCreationRule.id)
                .join(Diary, Diary.id == AutoCreationRule.diary_id)
                .where(
                    AutoCreationRule.diary_id == diary_id,
                    AutoCreationRule.source == "auto_name",
                    AutoCreationRule.enabled.is_(True),
                    Diary.deleted_at.is_(None),
                )
            )
        ).scalar_one_or_none()
        if rule_id is None:
            return NameRuleRun(set(), set())

        run_started = (await db.execute(select(func.now()))).scalar_one()
        result = await db.execute(
            select(Event.id)
            .where(
                Event.diary_id == diary_id,
                Event.entry_id.is_(None),
                Event.rules_evaluated_at.is_not(None),
                _event_in_dates(start, end),
                or_(Event.ends_at.is_(None), Event.ends_at <= func.now()),
                turned_on(),
            )
            .order_by(await _event_order(db, diary_id), Event.id)
        )
        event_ids = result.scalars().all()

    options = {"lift_past_limits": True, "only_rule_id": rule_id}
    made, failed = await _evaluate_events(
        diary_id,
        [(event_id, options) for event_id in event_ids],
        run_started,
        failure_log="name_rule_event_failed",
    )
    return NameRuleRun(made, failed)


@celery_app.task(name="app.workers.tasks.run_name_rule_task", bind=True, max_retries=3)
def run_name_rule_task(
    self, diary_id: str, days: int | None = None, until: str | None = None
) -> None:
    """The diary's name was added or changed: look back for events that mention it.

    *days* and *until* are ignored: a job queued by the release before 0029 has them.
    """
    try:
        run = run_sync(look_back_for_new_name(uuid.UUID(diary_id)))
        if run.failed:
            raise NameRuleIncomplete(f"{len(run.failed)} events failed")
    except Exception as exc:
        raise self.retry(exc=exc)


async def look_back_for_new_name(diary_id: uuid.UUID) -> NameRuleRun:
    """Choose the new name's past events and make their drafts (workers/name_picks.py).

    Raises ScanRunning while a scan or backfill holds the diary: its events may not all be
    stored yet. With no match stored nothing is chosen, and the next scan chooses.
    """
    from app.core.dependencies import get_redis
    from app.workers import name_picks

    if await get_redis().exists(f"scan_lock:{diary_id}"):
        raise ScanRunning(str(diary_id))
    await name_picks.pick_past_matches(diary_id, synced=False)
    return await name_picks.run_past_picks(diary_id)


async def _evaluate_events(
    diary_id: uuid.UUID,
    evaluations: list[tuple[uuid.UUID, dict]],
    started: datetime,
    *,
    failure_log: str,
) -> tuple[set[uuid.UUID], set[uuid.UUID]]:
    """Evaluate each (event id, options) in order.

    Returns the entries made since *started*, and the events that failed. A
    failed event is logged as *failure_log* and skipped.
    """
    from sqlalchemy import select

    from app.models import Entry, Event
    from app.workers.utils import db_session

    evaluated = []
    failed: set[uuid.UUID] = set()
    for event_id, options in evaluations:
        try:
            await _evaluate_rules_for_event(str(event_id), str(diary_id), **options)
        except Exception as exc:
            # The id and error type only: the message or traceback can carry
            # calendar details, as in the backfill.
            log.warning(
                failure_log,
                event_id=str(event_id),
                error_class=type(exc).__name__,
            )
            failed.add(event_id)
            continue
        evaluated.append(event_id)

    if not evaluated:
        return set(), failed
    async with db_session() as db:
        result = await db.execute(
            select(Entry.id)
            .join(Event, Event.entry_id == Entry.id)
            .where(Event.id.in_(evaluated), Entry.created_at >= started)
            .distinct()
        )
        return {row[0] for row in result.fetchall()}, failed


def _build_attendees(raw: list | None) -> list[dict]:
    """Convert a raw attendees value from Google Calendar into a cleaned list.

    Handles three malformed cases Google Calendar can return:
    - ``None`` / missing key → treated as empty list
    - Non-dict element inside the list → silently skipped
    - Valid dict attendee → normalised and included (only if name or email present)
    """
    attendees = []
    for a in raw or []:
        if not isinstance(a, dict):
            continue
        display_name = _strip_injection(str(a.get("displayName", "") or ""))
        email = str(a.get("email", "") or "")
        if display_name or email:
            attendees.append(
                {
                    "displayName": display_name,
                    "email": email,
                    "organizer": bool(a.get("organizer", False)),
                    "responseStatus": str(a.get("responseStatus", "") or ""),
                }
            )
    return attendees


def _strip_injection(text: str) -> str:
    """Remove obvious prompt-injection role markers."""
    patterns = [
        r"(?i)^\s*(SYSTEM|ASSISTANT|USER)\s*:",
        r"(?i)```[^`]*(?:SYSTEM|ASSISTANT|USER)[^`]*```",
    ]
    for p in patterns:
        text = re.sub(p, "", text, flags=re.MULTILINE)
    return text.strip()


# ---------------------------------------------------------------------------
# evaluate_rules_for_event
# ---------------------------------------------------------------------------


@celery_app.task(name="app.workers.tasks.evaluate_rules_for_event", bind=True, max_retries=3)
def evaluate_rules_for_event(self, event_id: str, diary_id: str) -> None:
    """Evaluate auto-creation rules against a newly ingested event."""
    try:
        run_sync(_evaluate_rules_for_event(event_id, diary_id))
    except Exception as exc:
        raise self.retry(exc=exc)


async def _evaluate_rules_for_event(
    event_id: str,
    diary_id: str,
    *,
    lift_past_limits: bool = False,
    only_rule_id: uuid.UUID | None = None,
) -> None:
    from app.workers.rules import evaluate_event_against_rules
    from app.workers.utils import db_session

    async with db_session() as db:
        await evaluate_event_against_rules(
            event_id,
            diary_id,
            db,
            lift_past_limits=lift_past_limits,
            only_rule_id=only_rule_id,
        )


# ---------------------------------------------------------------------------
# apply_rule_backfill
# ---------------------------------------------------------------------------


@celery_app.task(
    name="app.workers.tasks.apply_rule_backfill",
    bind=True,
    max_retries=3,
    default_retry_delay=30,
)
def apply_rule_backfill(self, rule_id: str, days: int) -> None:
    """Backfill rule evaluation against past events for the given rule."""
    try:
        run_sync(_apply_rule_backfill(rule_id, days))
    except Exception as exc:
        raise self.retry(exc=exc)


async def _apply_rule_backfill(rule_id_str: str, days: int) -> None:
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import select, update

    from app.models import AutoCreationRule, Diary, Event, User
    from app.services.calendar_choice import turned_on
    from app.services.tier import limits_for
    from app.workers.rules import evaluate_event_against_rules
    from app.workers.utils import db_session

    rule_uuid = uuid.UUID(rule_id_str)

    if days <= 0:
        log.warning("apply_rule_backfill_invalid_days", rule_id=rule_id_str, days=days)
        return

    since = datetime.now(UTC) - timedelta(days=days)

    async with db_session() as db:
        # Load the rule to get diary_id
        rule_result = await db.execute(
            select(AutoCreationRule).where(AutoCreationRule.id == rule_uuid)
        )
        rule = rule_result.scalar_one_or_none()
        if rule is None:
            log.warning("apply_rule_backfill_rule_not_found", rule_id=rule_id_str)
            return

        diary_id = rule.diary_id

        # The owner may have downgraded since the apply was queued.
        owner_tier = (
            await db.execute(
                select(User.subscription_tier)
                .join(Diary, Diary.owner_user_id == User.id)
                .where(Diary.id == diary_id)
            )
        ).scalar_one_or_none() or "free"
        cap = limits_for(owner_tier).scan_past_days
        if cap is not None and days > cap:
            log.info("backfill_not_on_plan", rule_id=rule_id_str, days=days, where="rule_apply")
            return

        # Load all events for this diary in the last `days` days (both attached and unattached)
        events_result = await db.execute(
            select(Event)
            .where(Event.diary_id == diary_id)
            .where(Event.occurred_at >= since)
            .where(turned_on())
            .order_by(Event.occurred_at.asc())
            .limit(5000)
        )
        events = list(events_result.scalars())

        # Update last_applied_at
        await db.execute(
            update(AutoCreationRule)
            .where(AutoCreationRule.id == rule_uuid)
            .values(last_applied_at=datetime.now(UTC))
        )
        await db.commit()

    # Process each event through the rules engine (each call gets its own session). Every rule
    # runs, but only the one applied is free of the limits on past events.
    for event in events:
        try:
            async with db_session() as db:
                await evaluate_event_against_rules(
                    str(event.id), str(diary_id), db, applied_rule_id=rule_uuid
                )
        except Exception:
            log.exception(
                "apply_rule_backfill_event_failed",
                rule_id=rule_id_str,
                event_id=str(event.id),
            )


# ---------------------------------------------------------------------------
# generate_entry_draft (LLM)
# ---------------------------------------------------------------------------


@celery_app.task(
    name="app.workers.tasks.generate_entry_draft",
    bind=True,
    max_retries=3,
    default_retry_delay=5,
)
def generate_entry_draft(
    self,
    entry_id: str,
    trigger: str = "background",
    coalesced: bool = False,
    job_id: str | None = None,
) -> None:
    """Draft an entry. *trigger* is "regenerate" when a person asked for it.

    *coalesced* marks a redraft queued by ``queue_redraft``; only it clears the
    entry's pending-redraft key. Tasks queued before 25.3 carry no trigger and
    run as background redrafts; tasks queued before 18.1-h carry no *coalesced*.
    *job_id* is the entry's "AI is working" row (row 38); tasks queued before it
    carry none and leave no trace.
    """
    # The task id keys the AI-draft reservation, so a redelivery never spends twice.
    run_sync(
        _generate_entry_draft(
            entry_id,
            trigger,
            reservation_key=self.request.id,
            coalesced=coalesced,
            job_id=job_id,
        )
    )


REDRAFT_WINDOW_SECONDS = 600
REDRAFT_KEY_TTL_SECONDS = 900


def _redraft_key(entry_id: uuid.UUID | str) -> str:
    return f"redraft_pending:{entry_id}"


async def enqueue_entry_draft(
    entry_id: uuid.UUID | str,
    *,
    trigger: Literal["background", "regenerate"] = "background",
    coalesced: bool = False,
    requested_by: uuid.UUID | None = None,
) -> None:
    """Queue a draft of *entry_id*, and record it so the entry shows "AI is working" (row 38).

    The only place a draft is queued. The job row is committed before the send,
    so the worker can find it. Row 100: the entry also records who asked
    (``requested_by``; None when the app queued it itself), so the finished draft is
    new for everyone but them. The indicator is best-effort: if the row cannot
    be written the draft is still queued, without one. If the send fails the row
    is removed and the error raised, as before.
    """
    from sqlalchemy import update

    from app.models import Entry
    from app.services import ai_draft_jobs
    from app.workers.utils import db_session

    job_id: uuid.UUID | None = None
    try:
        async with db_session() as db:
            job_id = await ai_draft_jobs.add_job(
                db,
                uuid.UUID(str(entry_id)),
                delay_seconds=REDRAFT_WINDOW_SECONDS if coalesced else 0,
            )
            await db.execute(
                update(Entry)
                .where(Entry.id == uuid.UUID(str(entry_id)))
                .values(ai_requested_by_user_id=requested_by)
            )
    except Exception:
        job_id = None
        log.warning("ai_draft_job_add_failed", entry_id=str(entry_id), exc_info=True)
    job = str(job_id) if job_id is not None else None
    try:
        if coalesced:
            generate_entry_draft.apply_async(
                (str(entry_id),),
                {"coalesced": True, "job_id": job},
                countdown=REDRAFT_WINDOW_SECONDS,
            )
        elif trigger == "regenerate":
            generate_entry_draft.delay(str(entry_id), trigger="regenerate", job_id=job)
        else:
            generate_entry_draft.delay(str(entry_id), job_id=job)
    except Exception:
        if job_id is not None:
            try:
                async with db_session() as db:
                    await ai_draft_jobs.finish_job(db, job_id)
            except Exception:
                log.warning("ai_draft_job_finish_failed", entry_id=str(entry_id), exc_info=True)
        raise


async def queue_redraft(entry_id: uuid.UUID) -> None:
    """Queue an automatic redraft of an existing entry, at most one per 10 minutes.

    A burst of changes to one entry (events joining it, cancelled or moved)
    queues a single redraft that runs after the burst, and so sees all of it.
    First drafts of new entries are not delayed: they go straight to ``enqueue_entry_draft``.
    """
    from app.core.dependencies import get_redis

    redis = None
    try:
        redis = get_redis()
        first = await redis.set(_redraft_key(entry_id), "1", nx=True, ex=REDRAFT_KEY_TTL_SECONDS)
    except Exception:
        # Coalescing is an optimisation; without Redis, redraft straight away.
        log.warning("redraft_coalescing_unavailable", entry_id=str(entry_id), exc_info=True)
        await enqueue_entry_draft(entry_id)
        return
    if first:
        try:
            await enqueue_entry_draft(entry_id, coalesced=True)
        except Exception:
            # The broker is down, so a fallback .delay would fail too. Release the
            # key, or every redraft for 15 minutes would be dropped as "coalesced".
            try:
                await redis.delete(_redraft_key(entry_id))
            except Exception:
                log.warning("redraft_key_release_failed", entry_id=str(entry_id), exc_info=True)
            raise
    else:
        log.info("redraft_coalesced", entry_id=str(entry_id))


async def _generate_entry_draft(
    entry_id_str: str,
    trigger: str = "background",
    *,
    reservation_key: str | None = None,
    coalesced: bool = False,
    job_id: str | None = None,
) -> None:
    from app.services import ai_draft_jobs
    from app.services.entry_location import update_place_and_weather
    from app.workers.llm import generate_draft_for_entry
    from app.workers.utils import db_session

    if coalesced:
        # Clear before the entry is read: a change from here on queues a new redraft.
        from app.core.dependencies import get_redis

        try:
            await get_redis().delete(_redraft_key(entry_id_str))
        except Exception:
            log.warning("redraft_key_clear_failed", entry_id=entry_id_str, exc_info=True)
    if trigger not in ("regenerate", "background"):
        log.warning("generate_entry_draft_unknown_trigger", entry_id=entry_id_str, trigger=trigger)
    why: Literal["regenerate", "background"] = (
        "regenerate" if trigger == "regenerate" else "background"
    )
    entry_uuid = uuid.UUID(entry_id_str)
    job_uuid = uuid.UUID(job_id) if job_id else None
    try:
        if job_uuid is not None:
            try:
                async with db_session() as db:
                    await ai_draft_jobs.mark_started(db, job_uuid, entry_uuid)
            except Exception:
                log.warning("ai_draft_job_mark_failed", entry_id=entry_id_str, exc_info=True)
        try:
            # Work out where the entry happened first, so the weather is for that place.
            async with db_session() as db:
                await update_place_and_weather(entry_uuid, db)
        except Exception as exc:  # never block draft on weather failure
            log.warning(
                "enrichment_weather_skipped_due_to_error",
                entry_id=entry_id_str,
                error=exc,
            )
        await generate_draft_for_entry(entry_uuid, trigger=why, reservation_key=reservation_key)
    finally:
        if job_uuid is not None:
            try:
                async with db_session() as db:
                    await ai_draft_jobs.finish_job(db, job_uuid)
            except Exception:
                log.warning("ai_draft_job_finish_failed", entry_id=entry_id_str, exc_info=True)


# ---------------------------------------------------------------------------
# refresh_entry_location (item 24)
# ---------------------------------------------------------------------------


@celery_app.task(
    name="app.workers.tasks.refresh_entry_location",
    bind=True,
    max_retries=3,
    default_retry_delay=10,
)
def refresh_entry_location(self, entry_id: str, refetch_weather: bool = False) -> None:
    """Work out an entry's place again and make its weather match.

    Queued when photos are added or removed, and when a person changes the
    entry's place, time zone or dates (*refetch_weather*).
    """
    try:
        run_sync(_refresh_entry_location(entry_id, refetch_weather=refetch_weather))
    except Exception as exc:
        raise self.retry(exc=exc)


async def _refresh_entry_location(entry_id_str: str, *, refetch_weather: bool = False) -> None:
    from app.services.entry_location import update_place_and_weather
    from app.workers.utils import db_session

    async with db_session() as db:
        await update_place_and_weather(uuid.UUID(entry_id_str), db, refetch_weather=refetch_weather)


@celery_app.task(name="app.workers.tasks.refresh_diary_locations", bind=True, max_retries=3)
def refresh_diary_locations(self, diary_id: str) -> None:
    """The diary's home place changed: refresh entries that have no place of their own."""
    try:
        run_sync(_refresh_diary_locations(diary_id))
    except Exception as exc:
        raise self.retry(exc=exc)


async def _refresh_diary_locations(diary_id_str: str) -> None:
    from sqlalchemy import or_, select

    from app.models import Entry
    from app.workers.utils import db_session

    async with db_session() as db:
        entry_ids = (
            (
                await db.execute(
                    select(Entry.id).where(
                        Entry.diary_id == uuid.UUID(diary_id_str),
                        Entry.deleted_at.is_(None),
                        or_(Entry.location_source.is_(None), Entry.location_source == "home"),
                    )
                )
            )
            .scalars()
            .all()
        )
    for entry_id in entry_ids:
        queue_location_refresh(entry_id)


def queue_location_refresh(entry_id: uuid.UUID | str, *, refetch_weather: bool = False) -> None:
    """Queue refresh_entry_location; a queue outage is logged, never raised to the caller."""
    try:
        refresh_entry_location.delay(str(entry_id), refetch_weather=refetch_weather)
    except Exception:
        log.exception("refresh_entry_location_queue_failed", entry_id=str(entry_id))


# ---------------------------------------------------------------------------
# backfill_diary
# ---------------------------------------------------------------------------


BACKFILL_LOCK_RETRIES = 5
BACKFILL_LOCK_RETRY_SECONDS = 60
BACKFILL_LOCKED_MESSAGE = "Another scan was still running. Try the backfill again in a few minutes."


@celery_app.task(
    name="app.workers.tasks.backfill_diary",
    bind=True,
    # Retries are used only to wait for the scan lock (BackfillLocked).
    max_retries=BACKFILL_LOCK_RETRIES,
    default_retry_delay=BACKFILL_LOCK_RETRY_SECONDS,
)
def backfill_diary(self, backfill_run_id: str) -> None:
    from app.workers.backfill import BackfillLocked

    try:
        run_sync(_backfill_diary(backfill_run_id))
    except BackfillLocked:
        # _backfill_diary has set the run back to pending, so the retried
        # delivery gets past its not-pending guard.
        try:
            raise self.retry(
                countdown=BACKFILL_LOCK_RETRY_SECONDS, max_retries=BACKFILL_LOCK_RETRIES
            ) from None
        except self.MaxRetriesExceededError:
            run_sync(_fail_locked_backfill(backfill_run_id))


async def _fail_locked_backfill(backfill_run_id_str: str) -> None:
    """The scan lock never came free: fail a run that is still waiting."""
    from sqlalchemy import select

    from app.models import BackfillRun
    from app.workers.utils import db_session

    async with db_session() as db:
        run = (
            await db.execute(
                select(BackfillRun).where(BackfillRun.id == uuid.UUID(backfill_run_id_str))
            )
        ).scalar_one_or_none()
        if run is None or run.status != "pending":
            return  # cancelled, or deleted with its diary, while it waited
        run.status = "failed"
        run.completed_at = datetime.now(tz=UTC)
        run.error = BACKFILL_LOCKED_MESSAGE


_BACKFILL_DISCONNECTED_MESSAGE = (
    "Google Calendar was disconnected during the backfill. Reconnect it and run the backfill again."
)
_BACKFILL_FAILED_MESSAGE = "The backfill stopped because of a problem. Try again later."
_BACKFILL_READ_ONLY_MESSAGE = "This diary is read-only on your plan, so the backfill didn't run."


async def _backfill_diary(backfill_run_id_str: str) -> None:
    from datetime import UTC, datetime

    from sqlalchemy import select

    from app.models import BackfillRun, Diary, OAuthToken, User
    from app.services.read_only import is_diary_read_only
    from app.services.tier import BACKFILL_LIMIT_NOTE, limits_for
    from app.workers.backfill import BackfillLocked, problems_message, run_backfill
    from app.workers.token_refresh import ensure_fresh_access_token
    from app.workers.utils import db_session

    backfill_run_id = uuid.UUID(backfill_run_id_str)

    async with db_session() as db:
        result = await db.execute(select(BackfillRun).where(BackfillRun.id == backfill_run_id))
        backfill_run = result.scalar_one_or_none()
        if backfill_run is None:
            return

        diary_result = await db.execute(
            select(Diary).where(Diary.id == backfill_run.diary_id, Diary.deleted_at.is_(None))
        )
        diary = diary_result.scalar_one_or_none()
        if diary is None:
            return

        token_result = await db.execute(
            select(OAuthToken).where(
                OAuthToken.user_id == diary.owner_user_id,
                OAuthToken.provider == "google",
            )
        )
        oauth_token = token_result.scalar_one_or_none()

        if backfill_run.status != "pending":
            # Cancelled before the worker got to it, or a duplicate delivery.
            log.info(
                "backfill_not_pending",
                backfill_run_id=backfill_run_id_str,
                status=backfill_run.status,
            )
            return

        # Only a run still pending may be marked failed; a cancelled one stays as it is.
        if await is_diary_read_only(db, diary):
            log.info("diary_read_only_skip", diary_id=str(diary.id), where="backfill")
            backfill_run.status = "failed"
            backfill_run.completed_at = datetime.now(tz=UTC)
            backfill_run.error = _BACKFILL_READ_ONLY_MESSAGE
            return

        # The owner may have downgraded since the run was queued.
        owner = await db.get(User, diary.owner_user_id)
        if owner is None or not limits_for(owner.subscription_tier).backfill:
            log.info("backfill_not_on_plan", diary_id=str(diary.id), where="backfill")
            backfill_run.status = "failed"
            backfill_run.completed_at = datetime.now(tz=UTC)
            backfill_run.error = BACKFILL_LIMIT_NOTE
            return

        backfill_run.status = "running"
        backfill_run.started_at = datetime.now(tz=UTC)

    if oauth_token is None or oauth_token.revoked_at is not None:
        async with db_session() as db:
            result = await db.execute(select(BackfillRun).where(BackfillRun.id == backfill_run_id))
            run = result.scalar_one()
            run.status = "failed"
            run.completed_at = datetime.now(tz=UTC)
            run.error = "No valid Google OAuth token"
        return

    async with db_session() as db:
        token_result = await db.execute(
            select(OAuthToken).where(
                OAuthToken.user_id == diary.owner_user_id,
                OAuthToken.provider == "google",
            )
        )
        oauth_token_fresh = token_result.scalar_one_or_none()
        if oauth_token_fresh is None:
            access_token = None
        else:
            access_token = await ensure_fresh_access_token(oauth_token_fresh, db)

    if oauth_token_fresh is None:
        # Disconnected while the backfill waited to start.
        async with db_session() as db:
            result = await db.execute(select(BackfillRun).where(BackfillRun.id == backfill_run_id))
            run = result.scalar_one()
            run.status = "failed"
            run.completed_at = datetime.now(tz=UTC)
            run.error = "No valid Google OAuth token"
        return

    if not access_token:
        async with db_session() as db:
            result = await db.execute(select(BackfillRun).where(BackfillRun.id == backfill_run_id))
            run = result.scalar_one()
            run.status = "failed"
            run.completed_at = datetime.now(tz=UTC)
            run.error = "Failed to refresh Google access token"
        return

    try:
        counts = await run_backfill(
            backfill_run_id=backfill_run_id,
            diary_id=backfill_run.diary_id,
            from_date=backfill_run.from_date,
            to_date=backfill_run.to_date,
            access_token=access_token,
            diary_timezone=diary.timezone,
        )
        async with db_session() as db:
            result = await db.execute(select(BackfillRun).where(BackfillRun.id == backfill_run_id))
            run = result.scalar_one()
            # A run cancelled mid-flight stops at the next chunk boundary; keep
            # its "cancelled" status instead of overwriting it.
            if run.status != "cancelled":
                run.status = "completed"
                run.completed_at = datetime.now(tz=UTC)
            run.events_ingested = counts.events_ingested
            run.entries_created = counts.entries_created
            run.error = problems_message(counts)
    except BackfillLocked:
        # A scan holds the lock. Put the run back to waiting; the task retries.
        async with db_session() as db:
            result = await db.execute(select(BackfillRun).where(BackfillRun.id == backfill_run_id))
            run = result.scalar_one()
            if run.status == "running":
                run.status = "pending"
                run.started_at = None
        raise
    except Exception as e:
        # Never log or store str(e): an HTTP error's text carries the Calendar URL,
        # and the calendar id is often an email address.
        import httpx

        log_extra: dict[str, object] = {"error_class": type(e).__name__}
        if isinstance(e, httpx.HTTPStatusError):
            log_extra["status_code"] = e.response.status_code
        log.error("backfill_error", backfill_run_id=backfill_run_id_str, **log_extra)
        if isinstance(e, httpx.HTTPStatusError) and e.response.status_code in (401, 403):
            message = _BACKFILL_DISCONNECTED_MESSAGE
        else:
            message = _BACKFILL_FAILED_MESSAGE
        async with db_session() as db:
            result = await db.execute(select(BackfillRun).where(BackfillRun.id == backfill_run_id))
            run = result.scalar_one()
            run.status = "failed"
            run.completed_at = datetime.now(tz=UTC)
            run.error = message
        raise


# ---------------------------------------------------------------------------
# process_photo_import (item 14: Google Photos picks)
# ---------------------------------------------------------------------------


@celery_app.task(name="app.workers.tasks.process_photo_import", bind=True)
def process_photo_import(
    self, import_id: str, list_attempt: int = 0, poll_s: float | None = None
) -> None:
    """Poll a Google Photos pick until it's done, then copy the photos onto the entry.

    Re-queues itself at Google's poll interval, so it finishes without the
    parent's page open.
    """
    run_sync(_process_photo_import(import_id, list_attempt=list_attempt, poll_s=poll_s))


async def _process_photo_import(
    import_id_str: str, list_attempt: int = 0, poll_s: float | None = None
) -> None:
    from app.workers.photo_imports import mark_failed, run_photo_import

    import_id = uuid.UUID(import_id_str)
    try:
        nxt = await run_photo_import(import_id, list_attempt=list_attempt, poll_s=poll_s)
    except Exception:
        # Nothing re-queues a crashed run: end it visibly rather than leave it waiting.
        log.exception("photo_import_crashed", import_id=import_id_str)
        try:
            await mark_failed(import_id)
        except Exception:
            log.exception("photo_import_mark_failed_failed", import_id=import_id_str)
        raise
    if nxt is None:
        return
    try:
        process_photo_import.apply_async(
            args=(import_id_str,),
            kwargs={"list_attempt": nxt.list_attempt, "poll_s": nxt.poll_s},
            countdown=nxt.countdown,
        )
    except Exception:
        # Nothing else would ever pick it up again: say so instead of waiting forever.
        log.exception("photo_import_requeue_failed", import_id=import_id_str)
        await mark_failed(import_id)
