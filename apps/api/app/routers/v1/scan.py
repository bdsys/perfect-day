"""Scan API endpoints."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user
from app.core.database import get_db
from app.core.dependencies import get_redis
from app.core.text import InputModel
from app.models import BackfillRun, OAuthToken, ScanJob, ScanRun, User
from app.routers.v1.diaries import _get_diary_or_404
from app.services.calendar_connection import calendar_state
from app.services.read_only import ensure_diary_writable
from app.services.tier import ensure_backfill_allowed

router = APIRouter(tags=["scan"])


class ScanRunRequest(BaseModel):
    past_days: int | None = Field(default=None, ge=1, le=3650)
    future_days: int | None = Field(default=None, ge=1, le=3650)


class ScanRunError(BaseModel):
    """What the page shows for one scan problem. The raw `detail` stays in the database."""

    source: str
    message: str


class ScanRunOut(BaseModel):
    id: uuid.UUID
    diary_id: uuid.UUID
    triggered_by: str
    started_at: datetime
    completed_at: datetime | None
    status: str
    events_calendar: int
    entries_created: int
    errors: list[ScanRunError] | None = None

    model_config = {"from_attributes": True}


async def _keeper_only(diary_id: uuid.UUID, user: User, db: AsyncSession) -> None:
    """Runs count calendar events and drafts made, which are not for viewers."""
    _, role = await _get_diary_or_404(diary_id, user, db)
    if role == "viewer":
        raise HTTPException(status_code=403, detail="forbidden")


@router.get("/diaries/{diary_id}/scan")
async def get_scan_config(
    diary_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> dict:
    diary, role = await _get_diary_or_404(diary_id, user, db)
    if role == "viewer":
        # Nothing about the owner's calendar or how the diary is scanned (Andrew, 2026-12-24).
        # Not a 403: the diary page asks before it knows the caller's role.
        return {"can_scan": False}
    result = await db.execute(select(ScanJob).where(ScanJob.diary_id == diary_id))
    job = result.scalar_one_or_none()
    # Scans read the OWNER's calendar, whoever is looking at the diary.
    owner_token = (
        await db.execute(
            select(OAuthToken).where(
                OAuthToken.user_id == diary.owner_user_id, OAuthToken.provider == "google"
            )
        )
    ).scalar_one_or_none()
    return {
        # Only the owner may scan: it reads their calendar (decision 2026-11-12).
        "can_scan": role is None,
        "calendar": calendar_state(owner_token),
        "scan_enabled": diary.scan_enabled,
        "scan_interval_minutes": diary.scan_interval_minutes,
        "last_scan_status": job.last_scan_status if job else None,
        "next_scan_after": job.next_scan_after if job else None,
        "consecutive_failures": job.consecutive_failures if job else 0,
    }


@router.post("/diaries/{diary_id}/scan/run", status_code=status.HTTP_202_ACCEPTED)
async def trigger_scan(
    diary_id: uuid.UUID,
    body: ScanRunRequest | None = None,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> dict:
    diary, _ = await _get_diary_or_404(diary_id, user, db, require_owner=True)
    await ensure_diary_writable(db, diary)
    if body and body.past_days:
        ensure_backfill_allowed(user.subscription_tier, body.past_days)

    r = get_redis()
    lock_key = f"scan_lock:{diary_id}"
    if await r.exists(lock_key):
        raise HTTPException(
            status_code=409,
            detail="scan_in_progress",
            headers={"Retry-After": "60"},
        )

    from app.workers.tasks import scan_diary

    # Reset backoff so the on-demand scan isn't suppressed
    result = await db.execute(select(ScanJob).where(ScanJob.diary_id == diary_id))
    job = result.scalar_one_or_none()
    if job:
        job.next_scan_after = None
    # Commit before queuing: a worker that still saw the backoff would end without scanning.
    await db.commit()
    past = body.past_days if body else None
    future = body.future_days if body else None
    scan_diary.delay(str(diary_id), past_days=past, future_days=future, triggered_by="manual")
    return {"queued": True}


@router.get("/diaries/{diary_id}/scan/runs", response_model=list[ScanRunOut])
async def list_scan_runs(
    diary_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> list[ScanRun]:
    await _keeper_only(diary_id, user, db)
    result = await db.execute(
        select(ScanRun)
        .where(ScanRun.diary_id == diary_id)
        .order_by(ScanRun.started_at.desc())
        .limit(50)
    )
    return list(result.scalars())


# ---------------------------------------------------------------------------
# Backfill
# ---------------------------------------------------------------------------


ALLOWED_BACKFILL_SOURCES = {"google_calendar"}


class BackfillRequest(InputModel):
    from_date: date
    to_date: date
    sources: list[str] = Field(default_factory=lambda: ["google_calendar"])

    @model_validator(mode="after")
    def _validate_range_and_sources(self) -> BackfillRequest:
        if self.from_date > self.to_date:
            raise ValueError("from_date must be <= to_date")
        if (self.to_date - self.from_date).days > 365:
            raise ValueError("range must be <= 365 days")
        unknown = set(self.sources) - ALLOWED_BACKFILL_SOURCES
        if unknown or not self.sources:
            raise ValueError(f"unsupported sources: {sorted(unknown) or 'empty'}")
        return self


class BackfillRunOut(BaseModel):
    id: uuid.UUID
    diary_id: uuid.UUID
    from_date: date
    to_date: date
    sources: list[str]
    status: str
    started_at: datetime | None
    completed_at: datetime | None
    events_ingested: int
    entries_created: int
    error: str | None

    model_config = {"from_attributes": True}


@router.post(
    "/diaries/{diary_id}/scan/backfill",
    response_model=BackfillRunOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def trigger_backfill(
    diary_id: uuid.UUID,
    body: BackfillRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> BackfillRun:
    diary, _ = await _get_diary_or_404(diary_id, user, db, require_owner=True)
    await ensure_diary_writable(db, diary)
    ensure_backfill_allowed(user.subscription_tier, None)

    r = get_redis()
    lock_key = f"scan_lock:{diary_id}"
    if await r.exists(lock_key):
        raise HTTPException(
            status_code=409,
            detail="scan_in_progress",
            headers={"Retry-After": "60"},
        )

    backfill_run = BackfillRun(
        diary_id=diary_id,
        from_date=body.from_date,
        to_date=body.to_date,
        sources=body.sources,
        status="pending",
    )
    db.add(backfill_run)
    await db.flush()
    await db.refresh(backfill_run)
    # Commit before queuing: the worker looks the run up by id and silently
    # returns if it cannot see the row yet, leaving the run "pending" forever.
    await db.commit()

    from app.workers.tasks import backfill_diary

    backfill_diary.delay(str(backfill_run.id))
    return backfill_run


@router.get(
    "/diaries/{diary_id}/scan/backfill/{run_id}",
    response_model=BackfillRunOut,
)
async def get_backfill_run(
    diary_id: uuid.UUID,
    run_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> BackfillRun:
    await _keeper_only(diary_id, user, db)
    result = await db.execute(
        select(BackfillRun).where(
            BackfillRun.id == run_id,
            BackfillRun.diary_id == diary_id,
        )
    )
    run = result.scalar_one_or_none()
    if run is None:
        raise HTTPException(status_code=404, detail="backfill_run_not_found")
    return run


_CANCELLABLE_BACKFILL_STATES = {"pending", "running"}


@router.delete(
    "/diaries/{diary_id}/scan/backfill/{run_id}",
    response_model=BackfillRunOut,
)
async def cancel_backfill_run(
    diary_id: uuid.UUID,
    run_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> BackfillRun:
    await _get_diary_or_404(diary_id, user, db, require_owner=True)
    result = await db.execute(
        select(BackfillRun).where(
            BackfillRun.id == run_id,
            BackfillRun.diary_id == diary_id,
        )
    )
    run = result.scalar_one_or_none()
    if run is None:
        raise HTTPException(status_code=404, detail="backfill_run_not_found")
    if run.status == "cancelled":
        return run
    if run.status not in _CANCELLABLE_BACKFILL_STATES:
        raise HTTPException(
            status_code=409,
            detail=f"cannot cancel run in status {run.status!r}",
        )
    run.status = "cancelled"
    if run.completed_at is None:
        run.completed_at = datetime.now(tz=UTC)
    await db.flush()
    await db.refresh(run)
    return run
