"""Sessions go a week after they expire; unexpired ones stay, revoked or not (row 135)."""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

from celery.schedules import crontab
from sqlalchemy import select

from app.models import RefreshToken, User
from app.services.session_cleanup import delete_expired_sessions
from app.workers import beat_tasks
from app.workers.celery_app import celery_app

NOW = datetime(2026, 12, 24, 4, 50, tzinfo=UTC)


def _token(user: User, expires_at: datetime, revoked: bool = False) -> RefreshToken:
    return RefreshToken(
        id=uuid.uuid4(),
        user_id=user.id,
        token_hash=uuid.uuid4().hex,
        family_id=uuid.uuid4(),
        expires_at=expires_at,
        revoked_at=expires_at - timedelta(days=20) if revoked else None,
    )


async def test_expired_sessions_older_than_a_week_are_deleted(client, db_session):
    user = User(id=uuid.uuid4(), email="sessions@example.com")
    db_session.add(user)
    await db_session.flush()
    gone = [_token(user, NOW - timedelta(days=8)), _token(user, NOW - timedelta(days=8), True)]
    kept = [
        _token(user, NOW - timedelta(days=6)),
        _token(user, NOW + timedelta(days=10)),
        _token(user, NOW + timedelta(days=10), revoked=True),
    ]
    db_session.add_all(gone + kept)
    kept_ids = {t.id for t in kept}
    await db_session.commit()

    assert await delete_expired_sessions(db_session, NOW) == 2
    await db_session.commit()

    db_session.expire_all()
    left = set((await db_session.execute(select(RefreshToken.id))).scalars())
    assert left == kept_ids
    assert await delete_expired_sessions(db_session, NOW) == 0


async def test_the_nightly_job_runs(client, db_session, monkeypatch):
    """The job itself, with the real clock."""

    @asynccontextmanager
    async def worker_session():
        yield db_session
        await db_session.commit()

    monkeypatch.setattr("app.workers.utils.db_session", worker_session)
    user = User(id=uuid.uuid4(), email="sessions-nightly@example.com")
    db_session.add(user)
    await db_session.flush()
    old = _token(user, datetime.now(UTC) - timedelta(days=30))
    db_session.add(old)
    old_id = old.id
    await db_session.commit()

    await beat_tasks._delete_expired_sessions()

    db_session.expire_all()
    assert await db_session.get(RefreshToken, old_id) is None


def test_the_nightly_task_is_scheduled():
    entry = celery_app.conf.beat_schedule["delete-expired-sessions"]
    assert entry["task"] == "app.workers.beat_tasks.delete_expired_sessions"
    assert entry["schedule"] == crontab(minute=50, hour=4)
