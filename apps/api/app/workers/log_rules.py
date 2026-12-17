"""Delete stored log lines that a "Don't keep" log rule matches (tracker row 117).

Fluent Bit stops storing such lines once it rereads the rules file (within a minute);
this removes the ones already stored. The admin panel queues it when a drop rule is
saved, and beat runs it every 15 minutes in case that was missed. Connects as
pd_log_pruner (LOGS_PRUNE_DATABASE_URL, NUC only), in batches, like the nightly prune.
"""

from __future__ import annotations

from collections.abc import Sequence

import structlog
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.services.log_rules import Rule, match_sql
from app.workers.celery_app import celery_app

log = structlog.get_logger()


def delete_matching(url: str, rules: Sequence[Rule], batch: int = 5000) -> int:
    """Delete lines any of `rules` matches; returns how many."""
    if not rules:
        return 0
    cond, params = match_sql(rules)
    # Only match_sql's fixed clauses are joined; every value is a bound parameter.
    sql = text(
        "DELETE FROM log_lines WHERE ctid IN "  # noqa: S608
        f"(SELECT ctid FROM log_lines WHERE {cond} LIMIT :batch)"
    )
    engine = create_engine(url, pool_pre_ping=True)
    deleted = 0
    try:
        while True:
            with engine.begin() as conn:
                n = conn.execute(sql, {**params, "batch": batch}).rowcount
            deleted += n
            if n < batch:
                return deleted
    finally:
        engine.dispose()


def drop_rules() -> list[Rule]:
    from app.models import LogRule

    engine = create_engine(get_settings().database_url_sync, pool_pre_ping=True)
    try:
        with Session(engine) as db:
            rows = db.scalars(select(LogRule).where(LogRule.action == "drop")).all()
            return [r.as_rule() for r in rows]
    finally:
        engine.dispose()


@celery_app.task(name="app.workers.log_rules.delete_dropped")
def delete_dropped() -> int:
    url = get_settings().logs_prune_database_url
    if not url:
        log.info("delete_dropped_skipped", reason="no logs database")
        return 0
    deleted = delete_matching(url, drop_rules())
    log.info("delete_dropped", deleted=deleted)
    return deleted
