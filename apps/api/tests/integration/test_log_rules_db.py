"""Log rules in the app database and the SQL that matches them (tracker row 117)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from app.models import LogRule
from app.services.log_rules import Rule, match_sql
from tests.integration.logs_helpers import add_line, create_logs_db, drop_logs_db

NOW = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)


@pytest.fixture
def logs_url(db_url_sync):
    url = create_logs_db(db_url_sync, "logs_rules_test")
    yield url
    drop_logs_db(db_url_sync, "logs_rules_test")


def test_the_migration_seeds_the_starting_rules(sync_engine):
    with Session(sync_engine) as db:
        rows = db.scalars(select(LogRule)).all()
    got = sorted((r.action, r.service, r.contains) for r in rows)
    assert got == [
        ("drop", "nuc:kernel", "[UFW "),
        ("drop", "nuc:kernel", 'profile="/usr/sbin/cupsd"'),
        ("drop", "nuc:kernel", 'profile="who"'),
        ("quiet", "nuc:docker.service", "error unmounting container"),
        ("quiet", "nuc:docker.service", "is already in progress"),
        ("quiet", "nuc:docker.service", "reading from a closed fifo"),
    ]
    assert all(r.note for r in rows)


def _matched(url: str, rules: list[Rule]) -> list[str]:
    cond, params = match_sql(rules)
    engine = create_engine(url)
    with engine.connect() as c:
        out = (
            c.execute(
                text(f"SELECT data->>'message' FROM log_lines WHERE {cond} ORDER BY time"),  # noqa: S608
                params,
            )
            .scalars()
            .all()
        )
    engine.dispose()
    return list(out)


def test_match_sql_respects_service_severity_and_case(logs_url):
    add_line(logs_url, NOW - timedelta(minutes=3), "nuc:kernel", "info", "[UFW BLOCK] IN=eno1")
    add_line(logs_url, NOW - timedelta(minutes=2), "api", "info", "[ufw block] in the api")
    add_line(logs_url, NOW - timedelta(minutes=1), "nuc:kernel", "error", "[UFW BLOCK] loud")
    rules = [Rule("drop", "[ufw ", "nuc:kernel", ("info",))]
    assert _matched(logs_url, rules) == ["[UFW BLOCK] IN=eno1"]


def test_match_sql_takes_percent_underscore_and_backslash_literally(logs_url):
    add_line(logs_url, NOW - timedelta(minutes=3), "api", "info", "it is 100%_done\\ now")
    add_line(logs_url, NOW - timedelta(minutes=2), "api", "info", "it is 1000xdone\\ now")
    add_line(logs_url, NOW - timedelta(minutes=1), "api", "info", "it's 'quoted' here")
    assert _matched(logs_url, [Rule("drop", "100%_done\\")]) == ["it is 100%_done\\ now"]
    assert _matched(logs_url, [Rule("drop", "'quoted'")]) == ["it's 'quoted' here"]


def test_no_rules_match_nothing(logs_url):
    add_line(logs_url, NOW, "api", "error", "anything")
    assert _matched(logs_url, []) == []
