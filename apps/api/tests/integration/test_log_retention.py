"""The nightly prune of the logs database (tracker row 115): rows older than the
retention setting are deleted, in batches; newer ones are kept. Uses a scratch
database on the test Postgres server, with the table Fluent Bit writes."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, text

from app.workers.log_retention import prune_logs_once

NOW = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)


@pytest.fixture
def logs_url(db_url_sync):
    admin = create_engine(db_url_sync, isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text("DROP DATABASE IF EXISTS logs_prune_test"))
        c.execute(text("CREATE DATABASE logs_prune_test"))
    url = db_url_sync.rsplit("/", 1)[0] + "/logs_prune_test"
    engine = create_engine(url)
    with engine.begin() as c:
        c.execute(
            text("CREATE TABLE log_lines (tag TEXT, time TIMESTAMP WITHOUT TIME ZONE, data JSONB)")
        )
    engine.dispose()
    yield url
    with admin.connect() as c:
        c.execute(text("DROP DATABASE IF EXISTS logs_prune_test WITH (FORCE)"))
    admin.dispose()


def _add(url: str, *ages_days: float) -> None:
    engine = create_engine(url)
    with engine.begin() as c:
        for age in ages_days:
            t = (NOW - timedelta(days=age)).replace(tzinfo=None)
            c.execute(text("INSERT INTO log_lines VALUES ('t', :t, '{}')"), {"t": t})
    engine.dispose()


def _ages(url: str) -> list[int]:
    engine = create_engine(url)
    with engine.connect() as c:
        rows = c.execute(text("SELECT time FROM log_lines ORDER BY time DESC")).scalars().all()
    engine.dispose()
    return [(NOW.replace(tzinfo=None) - t).days for t in rows]


def test_ninety_days_keeps_newer_rows(logs_url):
    _add(logs_url, 1, 89, 91, 400)
    assert prune_logs_once(logs_url, days=90, now=NOW) == 2
    assert _ages(logs_url) == [1, 89]


def test_one_day_keeps_only_today(logs_url):
    _add(logs_url, 0.1, 1.5, 3)
    assert prune_logs_once(logs_url, days=1, now=NOW) == 2
    assert _ages(logs_url) == [0]


def test_small_batches_still_delete_every_due_row(logs_url):
    _add(logs_url, 100, 120, 140, 5)
    assert prune_logs_once(logs_url, days=90, now=NOW, batch=1) == 3
    assert _ages(logs_url) == [5]


def test_nothing_due_deletes_nothing(logs_url):
    _add(logs_url, 1, 2)
    assert prune_logs_once(logs_url, days=90, now=NOW) == 0
    assert _ages(logs_url) == [1, 2]


@pytest.mark.parametrize("days", [800_000, 10**30])
def test_a_very_large_setting_still_runs_and_deletes_nothing(logs_url, monkeypatch, days):
    """The task itself: it used to stop with an OverflowError every night."""
    from app.core.config import get_settings
    from app.workers import log_retention

    _add(logs_url, 1, 400, 3000)
    settings = get_settings()
    monkeypatch.setattr(settings, "log_retention_days", days)
    monkeypatch.setattr(settings, "logs_prune_database_url", logs_url)
    assert log_retention.prune_logs() == 0
    assert _ages(logs_url) == [1, 400, 3000]
