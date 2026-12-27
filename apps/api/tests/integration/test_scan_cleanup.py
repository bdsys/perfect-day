"""Scan records go after 90 days; newer ones stay."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

from celery.schedules import crontab
from sqlalchemy import select

from app.models import ScanRun
from app.workers import beat_tasks
from app.workers.celery_app import celery_app
from tests.fixtures.factories import make_diary, make_user


async def test_the_nightly_job_deletes_records_over_90_days_old(client, db_session, monkeypatch):
    @asynccontextmanager
    async def worker_session():
        yield db_session
        await db_session.commit()

    monkeypatch.setattr("app.workers.utils.db_session", worker_session)
    diary = await make_diary(db_session, await make_user(db_session))
    now = datetime.now(UTC)

    def run(days: int, status: str = "success") -> ScanRun:
        at = now - timedelta(days=days)
        return ScanRun(diary_id=diary.id, triggered_by="beat", started_at=at, status=status)

    kept = [run(0, "running"), run(89)]
    db_session.add_all([*kept, run(91), run(400, "failed")])
    await db_session.commit()
    kept_ids = {r.id for r in kept}

    await beat_tasks._delete_old_scan_runs()

    db_session.expire_all()
    assert set((await db_session.execute(select(ScanRun.id))).scalars()) == kept_ids


def test_it_is_scheduled_nightly():
    entry = celery_app.conf.beat_schedule["delete-old-scan-runs"]
    assert entry["task"] == "app.workers.beat_tasks.delete_old_scan_runs"
    assert entry["schedule"] == crontab(minute=55, hour=4)
