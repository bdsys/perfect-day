"""Which Google calendars a diary reads (row 76). Owner only: they are the owner's calendars,
and their names are nobody else's business, not even another person's in the diary."""

from __future__ import annotations

import logging
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user
from app.core.database import get_db
from app.core.dependencies import get_redis
from app.core.text import InputModel
from app.models import Diary, DiaryCalendarFilter, OAuthToken, ScanJob, User
from app.routers.v1.diaries import _get_diary_or_404
from app.services import google_calendars
from app.services.calendar_choice import (
    MAIN_CALENDAR,
    MAX_CALENDARS,
    UnknownCalendar,
    chosen_rows,
    save_choice,
)
from app.services.calendar_connection import CalendarState, calendar_state
from app.services.google_calendars import GoogleCalendar
from app.services.google_photos import GoogleAuthError, GoogleError
from app.services.read_only import ensure_diary_writable

log = logging.getLogger(__name__)

router = APIRouter(tags=["calendars"])


class CalendarOut(BaseModel):
    id: str
    name: str | None  # None: the main calendar, when Google didn't list it
    main: bool
    shared: bool  # someone else's, shared with the owner
    selected: bool
    problem: str | None  # "gone" or "failed", as in DiaryCalendarFilter


class CalendarsOut(BaseModel):
    calendar: CalendarState  # the owner's connection, as in GET /diaries/{id}/scan
    max: int
    calendars: list[CalendarOut]


class CalendarsIn(InputModel):
    calendar_ids: Annotated[
        list[Annotated[str, Field(min_length=1, max_length=1024)]],
        Field(min_length=1, max_length=MAX_CALENDARS),
    ]


def _out(
    state: CalendarState, listed: list[GoogleCalendar], rows: list[DiaryCalendarFilter]
) -> CalendarsOut:
    on = {row.google_calendar_id: row for row in rows if row.enabled}
    calendars = [
        CalendarOut(
            id=c.id,
            name=c.name,
            main=c.main,
            shared=c.shared,
            selected=c.id in on or (not rows and c.main),
            problem=on[c.id].problem if c.id in on else None,
        )
        for c in listed
    ]
    known = {c.id for c in listed}
    if MAIN_CALENDAR not in known and MAIN_CALENDAR not in on:
        # Hidden in Google's own list, but everybody has one, and with no rows it is what the
        # diary reads: left out here, ticking another and saving would turn it off unseen.
        calendars.insert(
            0,
            CalendarOut(
                id=MAIN_CALENDAR,
                name=None,
                main=True,
                shared=False,
                selected=not rows,
                problem=None,
            ),
        )
    # Still ticked, but Google doesn't list it: deleted, no longer shared, or hidden there.
    calendars += [
        CalendarOut(
            id=id_,
            name=row.name,
            main=id_ == MAIN_CALENDAR,
            shared=False,
            selected=True,
            problem=row.problem,
        )
        for id_, row in on.items()
        if id_ not in known
    ]
    return CalendarsOut(calendar=state, max=MAX_CALENDARS, calendars=calendars)


async def _google_calendars(
    db: AsyncSession, owner_id: uuid.UUID
) -> tuple[CalendarState, list[GoogleCalendar]]:
    """The owner's connection, and their calendars if it works. 503 when Google doesn't answer."""
    from app.workers.token_refresh import ensure_fresh_access_token

    token = (
        await db.execute(
            select(OAuthToken).where(
                OAuthToken.user_id == owner_id, OAuthToken.provider == "google"
            )
        )
    ).scalar_one_or_none()
    state = calendar_state(token)
    if token is None or state != "connected":
        return state, []
    access_token = await ensure_fresh_access_token(token, db)
    # Keeps the refreshed token (or that it was revoked), and holds no transaction open
    # while Google answers.
    await db.commit()
    if access_token is None:
        if token.revoked_at is not None:
            return "lost", []
        raise HTTPException(status_code=503, detail="google_unavailable")
    try:
        return state, await google_calendars.list_calendars(access_token)
    except GoogleAuthError:
        # Not marked lost here: only a refused refresh or a scan decides that.
        raise HTTPException(status_code=503, detail="google_unavailable") from None
    except GoogleError as exc:
        log.warning("calendar_list_failed error=%s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="google_unavailable") from None


@router.get("/diaries/{diary_id}/calendars", response_model=CalendarsOut)
async def get_calendars(
    diary_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> CalendarsOut:
    """The owner's Google calendars, and which of them the diary reads. Asks Google."""
    await _get_diary_or_404(diary_id, user, db, require_owner=True)
    state, listed = await _google_calendars(db, user.id)
    if state != "connected":
        return CalendarsOut(calendar=state, max=MAX_CALENDARS, calendars=[])
    return _out(state, listed, await chosen_rows(db, diary_id))


@router.put("/diaries/{diary_id}/calendars", response_model=CalendarsOut)
async def set_calendars(
    diary_id: uuid.UUID,
    body: CalendarsIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> CalendarsOut:
    """Read exactly these calendars from now on; scans now if that turns one on.

    Checked against what the owner's Google account has: 422 calendar_unknown.
    """
    diary, _ = await _get_diary_or_404(diary_id, user, db, require_owner=True)
    await ensure_diary_writable(db, diary)
    state, listed = await _google_calendars(db, user.id)
    if state != "connected":
        raise HTTPException(status_code=409, detail="calendar_not_connected")

    # Google took a moment: the diary may have been deleted or handed over meanwhile.
    diary_row = (
        await db.execute(
            select(Diary)
            .where(
                Diary.id == diary_id, Diary.owner_user_id == user.id, Diary.deleted_at.is_(None)
            )
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if diary_row is None:
        raise HTTPException(status_code=404, detail="not_found")
    try:
        turned_one_on = await save_choice(
            db, diary_row, set(body.calendar_ids), {c.id: c for c in listed}
        )
    except UnknownCalendar:
        raise HTTPException(status_code=422, detail="calendar_unknown") from None
    if turned_one_on:
        job = (
            await db.execute(select(ScanJob).where(ScanJob.diary_id == diary_id))
        ).scalar_one_or_none()
        if job is not None:
            job.next_scan_after = None  # or the scan below is put off
    out = _out(state, listed, await chosen_rows(db, diary_id))
    scan_now = turned_one_on and diary_row.scan_enabled
    await db.commit()

    if scan_now:
        await _scan_now(diary_id)
    return out


async def _scan_now(diary_id: uuid.UUID) -> None:
    """Best effort: the choice is saved, and the next scan in turn follows it anyway."""
    from app.workers.tasks import scan_diary

    try:
        if not await get_redis().exists(f"scan_lock:{diary_id}"):
            scan_diary.delay(str(diary_id), triggered_by="manual")
    except Exception as exc:
        log.warning("calendar_choice_scan_failed error=%s", type(exc).__name__)
