"""Deletes the record of a scan after 90 days (design/02-data-model.md § Table retention).

A scan runs about once an hour for every diary and leaves a row each time.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import ScanRun

KEEP_DAYS = 90


async def delete_old_scan_runs(db: AsyncSession, now: datetime) -> int:
    """Returns the records deleted. Does not commit."""
    result = await db.execute(
        delete(ScanRun).where(ScanRun.started_at < now - timedelta(days=KEEP_DAYS))
    )
    return result.rowcount  # type: ignore[attr-defined]
