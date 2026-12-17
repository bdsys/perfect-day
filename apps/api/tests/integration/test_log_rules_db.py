"""Log rules in the app database and the SQL that matches them (tracker row 117)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, text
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


def test_delete_matching_removes_only_matching_lines(logs_url):
    from app.workers.log_rules import delete_matching

    add_line(logs_url, NOW - timedelta(minutes=5), "nuc:kernel", "info", "[UFW BLOCK] a")
    add_line(logs_url, NOW - timedelta(minutes=4), "nuc:kernel", "info", "[UFW BLOCK] b")
    add_line(logs_url, NOW - timedelta(minutes=3), "api", "info", "[UFW BLOCK] in the api")
    add_line(logs_url, NOW - timedelta(minutes=2), "nuc:kernel", "error", "real kernel error")
    add_line(logs_url, NOW - timedelta(minutes=1), "web", "info", "100x done")
    rules = [Rule("drop", "[ufw ", "nuc:kernel"), Rule("drop", "100%")]
    assert delete_matching(logs_url, rules, batch=1) == 2
    assert _matched(logs_url, [Rule("drop", " ")]) == [
        "[UFW BLOCK] in the api",
        "real kernel error",
        "100x done",
    ]


def test_delete_matching_with_no_rules_deletes_nothing(logs_url):
    from app.workers.log_rules import delete_matching

    add_line(logs_url, NOW, "api", "error", "anything")
    assert delete_matching(logs_url, []) == 0


def test_delete_dropped_task_uses_the_drop_rules(logs_url, db_url_sync, sync_engine, monkeypatch):
    from app.core.config import get_settings
    from app.workers import log_rules as task

    with Session(sync_engine) as db:
        db.add(LogRule(action="drop", contains="[UFW ", service="nuc:kernel"))
        db.add(LogRule(action="quiet", contains="error unmounting container"))
        db.commit()
    add_line(logs_url, NOW - timedelta(minutes=2), "nuc:kernel", "info", "[UFW BLOCK] a")
    add_line(logs_url, NOW - timedelta(minutes=1), "nuc:docker.service", "error",
             "error unmounting container x")  # fmt: skip
    monkeypatch.setattr(get_settings(), "logs_prune_database_url", logs_url)
    monkeypatch.setattr(get_settings(), "database_url_sync", db_url_sync)
    assert task.delete_dropped(all_time=True) == 1  # the docker line is a quiet rule: kept
    assert _matched(logs_url, [Rule("drop", " ")]) == ["error unmounting container x"]


def test_the_regular_run_looks_back_one_hour_and_a_save_looks_at_all(
    logs_url, db_url_sync, sync_engine, monkeypatch
):
    """Fluent Bit drops matching lines before they are stored, so the 15-minute run only
    needs the last hour (the time index; no scan of 90 days). Saving a rule deletes the
    older ones once."""
    from app.core.config import get_settings
    from app.workers import log_rules as task

    with Session(sync_engine) as db:
        db.add(LogRule(action="drop", contains="[UFW ", service="nuc:kernel"))
        db.commit()
    now = datetime.now(UTC)
    add_line(logs_url, now - timedelta(days=3), "nuc:kernel", "info", "[UFW BLOCK] old")
    add_line(logs_url, now - timedelta(minutes=10), "nuc:kernel", "info", "[UFW BLOCK] new")
    monkeypatch.setattr(get_settings(), "logs_prune_database_url", logs_url)
    monkeypatch.setattr(get_settings(), "database_url_sync", db_url_sync)
    assert task.delete_dropped() == 1
    assert _matched(logs_url, [Rule("drop", " ")]) == ["[UFW BLOCK] old"]
    assert task.delete_dropped(all_time=True) == 1
    assert _matched(logs_url, [Rule("drop", " ")]) == []


def test_saving_a_drop_rule_queues_the_all_time_run(monkeypatch):
    from app.admin import log_rules_page
    from app.workers.celery_app import celery_app

    sent = []
    monkeypatch.setattr(celery_app, "send_task", lambda name, **kw: sent.append((name, kw)))
    log_rules_page.queue_delete_dropped()
    assert sent == [
        ("app.workers.log_rules.delete_dropped", {"kwargs": {"all_time": True}, "retry": False})
    ]
