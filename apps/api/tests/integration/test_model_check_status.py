"""The weekly model check leaves its result for the admin panel (tracker row 62)."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import patch

from sqlalchemy.orm import Session

from app.models import AdminStatus
from tests.unit.test_model_check import _FakeAnthropic


async def test_model_check_writes_admin_status(client, sync_engine, monkeypatch):
    from app.workers.model_check import _check_and_record

    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    monkeypatch.setenv("ANTHROPIC_MODEL", "claude-opus-5-5")
    from app.core.config import get_settings

    get_settings.cache_clear()
    catalogue = [SimpleNamespace(id="claude-opus-5-5", created_at=datetime(2026, 9, 1, tzinfo=UTC))]
    with patch("anthropic.AsyncAnthropic", return_value=_FakeAnthropic(catalogue)):
        await _check_and_record()
    with Session(sync_engine) as db:
        row = db.get(AdminStatus, "model_check")
        assert row is not None
        assert row.value["warnings"] == []
        assert row.value["skipped"] is False
        assert row.value["configured"] == "claude-opus-5-5"
        assert row.value["checked_at"]


async def test_model_check_without_key_records_skipped(client, sync_engine, monkeypatch):
    from app.workers.model_check import _check_and_record

    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    from app.core.config import get_settings

    get_settings.cache_clear()
    await _check_and_record()
    with Session(sync_engine) as db:
        row = db.get(AdminStatus, "model_check")
        assert row is not None
        assert row.value["skipped"] is True


def test_heartbeat_is_scheduled_every_5_minutes():
    from datetime import timedelta

    from app.workers.celery_app import celery_app

    entry = celery_app.conf.beat_schedule["admin-heartbeat"]
    assert entry["task"] == "app.workers.beat_tasks.heartbeat"
    assert entry["schedule"] == timedelta(minutes=5)
