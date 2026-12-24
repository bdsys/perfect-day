"""A message's IP goes after LOG_RETENTION_DAYS; the rest stays (tracker row 123)."""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

from celery.schedules import crontab
from sqlalchemy import select

from app.models import DeveloperMessage, User
from app.services.developer_messages import clear_old_message_ips
from app.workers import beat_tasks
from app.workers.celery_app import celery_app

NOW = datetime(2026, 12, 19, 4, 40, tzinfo=UTC)


async def test_ip_cleared_after_90_days_rest_kept(client, db_session):
    user = User(id=uuid.uuid4(), email="sweep@example.com")
    db_session.add(user)
    await db_session.flush()
    ids = {}
    for days in (91, 89):
        ids[days] = uuid.uuid4()
        db_session.add(
            DeveloperMessage(
                id=ids[days],
                user_id=user.id,
                callback_email="me@example.org",
                body="Hi",
                created_at=NOW - timedelta(days=days),
                sender_ip="203.0.113.7",
                sender_country="US",
                sender_browser="UA",
            )
        )
    await db_session.commit()

    assert await clear_old_message_ips(db_session, NOW, 90) == 1
    await db_session.commit()

    db_session.expire_all()
    rows = {m.id: m for m in (await db_session.execute(select(DeveloperMessage))).scalars()}
    old, recent = rows[ids[91]], rows[ids[89]]
    assert (old.sender_ip, old.sender_country, old.sender_browser, old.body) == (
        None,
        "US",
        "UA",
        "Hi",
    )
    assert recent.sender_ip == "203.0.113.7"
    assert await clear_old_message_ips(db_session, NOW, 90) == 0


async def test_the_nightly_job_runs(client, db_session, monkeypatch):
    """The job itself, with the real clock and LOG_RETENTION_DAYS."""

    @asynccontextmanager
    async def worker_session():
        yield db_session
        await db_session.commit()

    monkeypatch.setattr("app.workers.utils.db_session", worker_session)
    user = User(id=uuid.uuid4(), email="nightly@example.com")
    db_session.add(user)
    await db_session.flush()
    mid = uuid.uuid4()
    db_session.add(
        DeveloperMessage(
            id=mid,
            user_id=user.id,
            callback_email="me@example.org",
            body="Hi",
            created_at=datetime.now(UTC) - timedelta(days=91),
            sender_ip="203.0.113.7",
        )
    )
    await db_session.commit()

    await beat_tasks._clear_old_message_ips()

    db_session.expire_all()
    assert (await db_session.get(DeveloperMessage, mid)).sender_ip is None


async def test_the_nightly_job_runs_with_a_very_large_setting(client, db_session, monkeypatch):
    """The sweep shares LOG_RETENTION_DAYS, so it stopped with the same error."""
    from app.core.config import get_settings

    @asynccontextmanager
    async def worker_session():
        yield db_session
        await db_session.commit()

    monkeypatch.setattr("app.workers.utils.db_session", worker_session)
    monkeypatch.setattr(get_settings(), "log_retention_days", 10**30)
    user = User(id=uuid.uuid4(), email="century@example.com")
    db_session.add(user)
    await db_session.flush()
    message = DeveloperMessage(
        id=uuid.uuid4(),
        user_id=user.id,
        callback_email="me@example.org",
        body="Hi",
        created_at=datetime.now(UTC) - timedelta(days=400),
        sender_ip="203.0.113.7",
    )
    db_session.add(message)
    await db_session.commit()

    await beat_tasks._clear_old_message_ips()

    await db_session.refresh(message)
    assert message.sender_ip == "203.0.113.7"


def test_the_sweep_is_scheduled():
    entry = celery_app.conf.beat_schedule["clear-old-message-ips"]
    assert entry["task"] == "app.workers.beat_tasks.clear_old_message_ips"
    assert entry["schedule"] == crontab(minute=40, hour=4)
    assert entry["task"] == beat_tasks.clear_old_message_ips.name
