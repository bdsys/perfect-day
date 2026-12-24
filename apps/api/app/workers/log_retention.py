"""Delete log lines older than LOG_RETENTION_DAYS from the logs database (tracker row 115).

Beat runs `prune_logs` once a night. It connects as pd_log_pruner, which can only read
and delete `log_lines`, through LOGS_PRUNE_DATABASE_URL; that is set on the NUC only
(docker-compose.nuc.yml), so in dev and CI the task does nothing. Rows are deleted in
batches so one night's work never holds a long lock while Fluent Bit is writing.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import structlog
from sqlalchemy import create_engine, text

from app.core.config import get_settings
from app.workers.celery_app import celery_app

log = structlog.get_logger()

DEFAULT_DAYS = 90
# 100 years. Counting back a few hundred thousand days passes the calendar's first year
# and raises OverflowError, which stopped the nightly job.
MAX_DAYS = 36_500

_DELETE = text(
    "DELETE FROM log_lines WHERE ctid IN "
    "(SELECT ctid FROM log_lines WHERE time < :cutoff LIMIT :batch)"
)


def retention_days(value: int) -> int:
    """Whole days to keep. Below 1 would delete every line: refused, 90 kept. Above 100
    years: 100 years, never 90, which would delete lines someone asked to keep."""
    if value < 1:
        log.warning("log_retention_days_refused", value=value, kept=DEFAULT_DAYS)
        return DEFAULT_DAYS
    if value > MAX_DAYS:
        log.warning("log_retention_days_capped", kept=MAX_DAYS)
        return MAX_DAYS
    return value


def prune_logs_once(url: str, days: int, now: datetime, batch: int = 5000) -> int:
    """Delete rows older than `days` before `now`; returns how many were deleted.

    The table's time column has no zone and holds UTC (Fluent Bit's connection sets it).
    """
    cutoff = (now.astimezone(UTC) - timedelta(days=days)).replace(tzinfo=None)
    engine = create_engine(url, pool_pre_ping=True)
    deleted = 0
    try:
        while True:
            with engine.begin() as conn:
                n = conn.execute(_DELETE, {"cutoff": cutoff, "batch": batch}).rowcount
            deleted += n
            if n < batch:
                return deleted
    finally:
        engine.dispose()


@celery_app.task(name="app.workers.log_retention.prune_logs")
def prune_logs() -> int:
    settings = get_settings()
    if not settings.logs_prune_database_url:
        log.info("prune_logs_skipped", reason="no logs database")
        return 0
    days = retention_days(settings.log_retention_days)
    deleted = prune_logs_once(settings.logs_prune_database_url, days, datetime.now(UTC))
    log.info("prune_logs", deleted=deleted, days=days)
    return deleted
