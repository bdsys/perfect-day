""" "Scan now" always leads to a scan: the job must not run before the page's change is saved,
and the auto-scan switch is about automatic scans only."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import sqlalchemy as sa
from sqlalchemy import select, update

from app.models import Diary, ScanJob, ScanRun
from app.workers.calendar_sync import CalendarSync
from tests.integration.sharing_helpers import register
from tests.integration.test_calendar_connection import _diary_with_google


async def test_the_backoff_is_cleared_before_the_scan_is_queued(client, db_session, db_url_sync):
    auth = await register(client, "scan-now-commit@example.com")
    r = await client.post("/v1/diaries", json={"name": "D", "timezone": "UTC"}, headers=auth)
    diary_id = r.json()["id"]
    await db_session.execute(
        update(ScanJob)
        .where(ScanJob.diary_id == diary_id)
        .values(next_scan_after=datetime.now(UTC) + timedelta(hours=1))
    )
    await db_session.commit()
    seen: list[datetime | None] = []

    def worker_starts_at_once(*args, **kwargs):
        """What a worker that picks the job up this instant finds in the database."""
        engine = sa.create_engine(db_url_sync)
        with engine.connect() as conn:
            seen.append(
                conn.execute(
                    select(ScanJob.next_scan_after).where(ScanJob.diary_id == diary_id)
                ).scalar_one()
            )
        engine.dispose()

    with patch("app.workers.tasks.scan_diary.delay", side_effect=worker_starts_at_once):
        r = await client.post(f"/v1/diaries/{diary_id}/scan/run", headers=auth)

    assert r.status_code == 202
    assert seen == [None]


async def _runs_after_scan(db_session, diary, triggered_by: str) -> int:
    from app.workers.tasks import _scan_diary

    with (
        patch("app.workers.token_refresh.ensure_fresh_access_token", AsyncMock(return_value="tok")),
        patch("app.workers.calendar_sync.sync_calendar", AsyncMock(return_value=CalendarSync())),
    ):
        await _scan_diary(str(diary.id), triggered_by=triggered_by)
    return await db_session.scalar(
        select(sa.func.count()).select_from(ScanRun).where(ScanRun.diary_id == diary.id)
    )


async def test_scan_now_works_with_auto_scan_off(client, db_session):
    diary = await _diary_with_google(db_session)
    await db_session.execute(
        update(Diary).where(Diary.id == diary.id).values(scan_enabled=False)
    )
    await db_session.commit()

    assert await _runs_after_scan(db_session, diary, "beat") == 0
    assert await _runs_after_scan(db_session, diary, "manual") == 1
