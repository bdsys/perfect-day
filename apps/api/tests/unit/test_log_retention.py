"""How many days of log lines are kept (tracker row 115): LOG_RETENTION_DAYS, whole days;
a value below 1 would delete everything, so it is refused and 90 kept."""

import pytest

from app.workers.log_retention import retention_days


@pytest.mark.parametrize(("value", "kept"), [(90, 90), (1, 1), (365, 365), (0, 90), (-3, 90)])
def test_retention_days(value: int, kept: int) -> None:
    assert retention_days(value) == kept


@pytest.mark.parametrize("value", [36_501, 800_000, 10**9, 10**30])
def test_a_very_large_setting_is_capped_at_100_years_never_shortened_to_the_default(
    value: int,
) -> None:
    """Someone asking for longer than the calendar allows wants the lines kept: falling
    back to 90 days would delete them."""
    assert retention_days(value) == 36_500


def test_a_century_can_be_counted_back_from_now() -> None:
    from datetime import UTC, datetime, timedelta

    assert datetime.now(UTC) - timedelta(days=retention_days(10**30))


def test_default_setting_is_90_days() -> None:
    from app.core.config import Settings

    assert Settings.model_fields["log_retention_days"].default == 90
    assert Settings.model_fields["logs_prune_database_url"].default == ""


def test_prune_task_is_scheduled_nightly() -> None:
    from celery.schedules import crontab

    from app.workers.celery_app import celery_app

    entry = celery_app.conf.beat_schedule["prune-logs"]
    assert entry["task"] == "app.workers.log_retention.prune_logs"
    assert entry["schedule"] == crontab(minute=30, hour=4)


def test_prune_task_does_nothing_without_a_logs_database(monkeypatch) -> None:
    from app.core.config import get_settings
    from app.workers import log_retention

    monkeypatch.setattr(get_settings(), "logs_prune_database_url", "")
    called = []
    monkeypatch.setattr(log_retention, "prune_logs_once", lambda *a, **k: called.append(a) or 0)
    assert log_retention.prune_logs() == 0
    assert called == []


@pytest.mark.parametrize("raw", ["abc", "", "12.5", "ninety"])
def test_a_retention_setting_that_isnt_a_whole_number_keeps_90_and_the_app_starts(
    monkeypatch, raw: str
) -> None:
    """A typo in LOG_RETENTION_DAYS must not stop the shared settings from loading (the
    API and the worker read them), and must not delete everything."""
    monkeypatch.setenv("MASTER_SECRET", "a" * 64)
    monkeypatch.setenv("OAUTH_TOKEN_SECRET", "b" * 64)
    monkeypatch.setenv("LOG_RETENTION_DAYS", raw)
    from app.core.config import Settings

    assert Settings().log_retention_days == 90  # type: ignore[call-arg]


def test_a_whole_number_setting_is_read(monkeypatch) -> None:
    monkeypatch.setenv("MASTER_SECRET", "a" * 64)
    monkeypatch.setenv("OAUTH_TOKEN_SECRET", "b" * 64)
    monkeypatch.setenv("LOG_RETENTION_DAYS", " 120 ")
    from app.core.config import Settings

    assert Settings().log_retention_days == 120  # type: ignore[call-arg]
