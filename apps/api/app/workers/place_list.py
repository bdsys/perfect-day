"""Keep the offline town list loaded and fresh (tracker row 89).

Beat runs `refresh_place_list` every hour; most runs read one row and stop.
- An empty list loads the copy shipped in the API image, if the build got one.
- A list older than PLACE_LIST_MAX_AGE_DAYS is downloaded again from GeoNames
  (0 turns refreshing off). The download is the same public file for everyone and
  sends nothing about families.
- A failed download or a list that does not check out keeps the old list, records
  why (the admin panel shows it) and is not tried again for 24 hours.
- After a load, photo places still without a town are worked out again.
"""

from __future__ import annotations

import tempfile
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import structlog
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models import Entry, Place, PlaceListStatus
from app.services.places import PlaceListError, iter_place_files, replace_place_list
from app.workers.celery_app import celery_app
from app.workers.utils import db_session, run_sync

log = structlog.get_logger()

MIN_ROWS = 100_000  # GeoNames cities1000 has about 130,000
LOCK_KEY = 89_001  # Postgres advisory lock: one refresh at a time
RETRY_AFTER = timedelta(hours=24)
FILES = ("cities1000.zip", "admin1CodesASCII.txt", "countryInfo.txt")
MAX_FILE_BYTES = 50 * 1024 * 1024
TIMEOUT_SECONDS = 120


@celery_app.task(name="app.workers.place_list.refresh_place_list")
def refresh_place_list_task() -> None:
    run_sync(refresh_place_list())


def _has_copy(directory: Path) -> bool:
    return (directory / "cities1000.zip").exists() or (directory / "cities1000.txt").exists()


def _copy_date(directory: Path) -> date:
    first = directory / "cities1000.zip"
    if not first.exists():
        first = directory / "cities1000.txt"
    return datetime.fromtimestamp(first.stat().st_mtime, tz=UTC).date()


async def _download(base_url: str, into: Path, transport: httpx.AsyncBaseTransport | None) -> None:
    async with httpx.AsyncClient(
        transport=transport, timeout=TIMEOUT_SECONDS, follow_redirects=True
    ) as client:
        for name in FILES:
            async with client.stream("GET", base_url.rstrip("/") + "/" + name) as resp:
                if resp.status_code != 200:
                    raise PlaceListError(f"{name}: HTTP {resp.status_code}")
                size = 0
                with open(into / name, "wb") as f:
                    async for chunk in resp.aiter_bytes():
                        size += len(chunk)
                        if size > MAX_FILE_BYTES:
                            raise PlaceListError(f"{name}: larger than {MAX_FILE_BYTES} bytes")
                        f.write(chunk)


async def _record_failure(db: AsyncSession, reason: str, now: datetime) -> None:
    await db.rollback()
    values = {"last_error": reason[:500], "last_error_at": now}
    await db.execute(
        insert(PlaceListStatus)
        .values(id=1, **values)
        .on_conflict_do_update(index_elements=["id"], set_=values)
    )
    await db.commit()


async def _name_waiting_photo_places(db: AsyncSession) -> int:
    from app.workers.tasks import queue_location_refresh

    ids = (
        await db.execute(
            select(Entry.id).where(
                Entry.location_source == "photo",
                Entry.location_name.is_(None),
                Entry.deleted_at.is_(None),
            )
        )
    ).scalars()
    count = 0
    for entry_id in ids:
        queue_location_refresh(entry_id)
        count += 1
    return count


async def _load(db: AsyncSession, directory: Path, source_date: date) -> int:
    rows = await replace_place_list(
        db, iter_place_files(directory), source_date=source_date, min_rows=MIN_ROWS
    )
    queued = await _name_waiting_photo_places(db)
    log.info("place_list_loaded", rows=rows, photo_places_queued=queued)
    return rows


async def _refresh(
    db: AsyncSession, now: datetime, transport: httpx.AsyncBaseTransport | None
) -> str:
    settings = get_settings()
    empty = (await db.execute(select(Place.geonameid).limit(1))).first() is None
    status = await db.get(PlaceListStatus, 1)
    max_age = settings.place_list_max_age_days

    shipped_failed = False
    if empty:
        shipped = Path(settings.place_list_dir)
        if _has_copy(shipped):
            try:
                await _load(db, shipped, _copy_date(shipped))
                return "loaded_shipped"
            except Exception as exc:  # any damage: record it and try a download instead
                reason = f"shipped copy: {exc or type(exc).__name__}"
                log.warning("place_list_shipped_copy_unusable", reason=reason)
                await _record_failure(db, reason, now)
                status = await db.get(PlaceListStatus, 1)
                shipped_failed = True
    if max_age <= 0:
        return "failed" if shipped_failed else "off"
    if not empty and status is not None and status.loaded_at is not None:
        if now - status.loaded_at < timedelta(days=max_age):
            return "fresh"
    if not shipped_failed and status is not None and status.last_error_at is not None:
        if now - status.last_error_at < RETRY_AFTER:
            return "waiting"

    try:
        with tempfile.TemporaryDirectory(prefix="geonames-") as tmp:
            await _download(settings.place_list_url, Path(tmp), transport)
            await _load(db, Path(tmp), now.date())
        return "downloaded"
    except Exception as exc:  # anything: record it and wait a day, never retry hourly
        reason = str(exc) or type(exc).__name__
        log.warning("place_list_refresh_failed", reason=reason)
        await _record_failure(db, reason, now)
        return "failed"


async def refresh_place_list(
    db_factory: Callable[[], Any] = db_session,
    *,
    now: datetime | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> str:
    """Load or refresh the town list if it needs it; returns what happened (for logs and tests)."""
    now = now or datetime.now(tz=UTC)
    async with db_factory() as lock_db:
        got = (
            await lock_db.execute(text("SELECT pg_try_advisory_xact_lock(:k)"), {"k": LOCK_KEY})
        ).scalar_one()
        if not got:
            return "busy"
        try:
            async with db_factory() as db:
                result = await _refresh(db, now, transport)
        finally:
            await lock_db.rollback()  # releases the lock
    log.info("place_list_refreshed", result=result)
    return result
