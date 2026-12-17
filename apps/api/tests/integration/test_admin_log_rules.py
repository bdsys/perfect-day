"""The admin panel's Log rules page (tracker row 117): add (after a preview), edit and
delete rules; every change audited and written to the collector's file; saving a drop
rule queues the deletion of the stored lines it matches."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AuditLog, LogRule
from tests.integration.admin_helpers import admin_sign_in, csrf_from, make_admin
from tests.integration.logs_helpers import add_line, create_logs_db, drop_logs_db

NOW = datetime.now(UTC)
DB = "logs_rules_page_test"


@pytest.fixture
def rules_file(tmp_path, admin_client):
    from app.admin.config import get_admin_settings

    path = tmp_path / "log-rules" / "rules.tsv"
    path.parent.mkdir()
    get_admin_settings().log_rules_file = str(path)
    yield path
    get_admin_settings().log_rules_file = ""


@pytest.fixture
def logs_url(db_url_sync, admin_client):
    from app.admin import logs as admin_logs
    from app.admin.config import get_admin_settings

    url = create_logs_db(db_url_sync, DB)
    get_admin_settings().logs_database_url = url
    yield url
    get_admin_settings().logs_database_url = ""
    admin_logs.reset_logs_engines()
    drop_logs_db(db_url_sync, DB)


@pytest.fixture
def queued(monkeypatch):
    from app.admin import log_rules_page

    calls: list[str] = []
    monkeypatch.setattr(log_rules_page, "queue_delete_dropped", lambda: calls.append("queued"))
    return calls


def _rules(sync_engine) -> list[LogRule]:
    with Session(sync_engine) as db:
        return list(db.scalars(select(LogRule).order_by(LogRule.created_at)))


def _audit(sync_engine) -> list[str]:
    with Session(sync_engine) as db:
        rows = db.scalars(select(AuditLog).where(AuditLog.action.like("admin.log_rule.%")))
        return sorted(a.action for a in rows)


async def _signed_in(client, sync_engine) -> str:
    make_admin(sync_engine)
    return await admin_sign_in(client)


def _form(csrf: str, **kw) -> dict:
    data = {"csrf": csrf, "action": "drop", "contains": "", "service": "", "note": ""}
    data.update(kw)
    return data


async def test_signed_out_is_sent_to_sign_in(admin_client):
    r = await admin_client.get("/log-rules")
    assert r.status_code in (302, 303, 307)


async def test_the_list_shows_each_rule_with_its_matches(admin_client, sync_engine, logs_url):
    csrf = await _signed_in(admin_client, sync_engine)
    with Session(sync_engine) as db:
        db.add(LogRule(action="drop", contains="[UFW ", service="nuc:kernel", note="firewall"))
        db.add(LogRule(action="quiet", contains="closed fifo", note="docker"))
        db.add(LogRule(action="drop", contains="profile=", service="nuc:kernel", note="apparmor"))
        db.commit()
    add_line(logs_url, NOW - timedelta(hours=1), "nuc:kernel", "info", "[UFW BLOCK] a")
    add_line(logs_url, NOW - timedelta(hours=2), "nuc:kernel", "info", "[UFW BLOCK] b")
    add_line(logs_url, NOW - timedelta(days=2), "nuc:kernel", "info", "[UFW BLOCK] old")
    html = (await admin_client.get("/log-rules")).text
    assert "Don&#39;t keep" in html and "Don&#39;t count" in html
    assert "[UFW " in html and "firewall" in html and "closed fifo" in html
    assert re.search(r"\[UFW .*?2 still stored, being deleted", html, re.S), (
        "drop rule: stored leftovers"
    )
    assert re.search(r"closed fifo.*?<td[^>]*>0</td>", html, re.S), "quiet rule: its 24 h count"
    assert re.search(r"profile=.*?Dropped before storing", html, re.S), "a drop rule with none left"
    assert csrf


async def test_adding_needs_a_preview_first(
    admin_client, sync_engine, logs_url, rules_file, queued
):
    csrf = await _signed_in(admin_client, sync_engine)
    add_line(logs_url, NOW - timedelta(minutes=5), "api", "info", "noisy <script>x</script> line")
    add_line(logs_url, NOW - timedelta(minutes=4), "worker", "info", "noisy in worker")
    form = _form(csrf, contains="NOISY", service="api", note="too loud")
    r = await admin_client.post("/log-rules/save", data=form)
    assert r.status_code == 200, "no preview yet: shows it instead of saving"
    assert _rules(sync_engine) == []
    assert "1 line in the last 24 h" in r.text
    assert "&lt;script&gt;x&lt;/script&gt;" in r.text and "<script>x" not in r.text
    r = await admin_client.post("/log-rules/save", data={**form, "previewed": "1"})
    assert r.status_code == 303 and r.headers["location"] == "/log-rules"
    [rule] = _rules(sync_engine)
    assert (rule.action, rule.contains, rule.service, rule.note) == (
        "drop",
        "NOISY",
        "api",
        "too loud",
    )
    assert _audit(sync_engine) == ["admin.log_rule.create"]
    assert rules_file.read_text().splitlines()[1:] == ["api\t\tnoisy"]
    assert queued == ["queued"]


async def test_preview_counts_and_shows_the_newest_five(admin_client, sync_engine, logs_url):
    csrf = await _signed_in(admin_client, sync_engine)
    for i in range(7):
        add_line(logs_url, NOW - timedelta(minutes=10 - i), "api", "error", f"boom {i}")
    r = await admin_client.post(
        "/log-rules/preview", data=_form(csrf, action="quiet", contains="boom")
    )
    assert "7 lines in the last 24 h" in r.text
    assert "boom 6" in r.text and "boom 2" in r.text and "boom 1" not in r.text


async def test_invalid_rules_are_refused_with_a_message(admin_client, sync_engine, rules_file):
    csrf = await _signed_in(admin_client, sync_engine)
    for contains, message in (("ab", "at least 3"), ("a\tbcd", "tab or a new line")):
        r = await admin_client.post(
            "/log-rules/save", data={**_form(csrf, contains=contains), "previewed": "1"}
        )
        assert r.status_code == 200 and message in r.text
    r = await admin_client.post(
        "/log-rules/save", data={**_form(csrf, contains="abcd", service="evil"), "previewed": "1"}
    )
    assert "Choose a service from the list." in r.text
    assert _rules(sync_engine) == []


async def test_severities_are_saved(admin_client, sync_engine, rules_file, queued):
    csrf = await _signed_in(admin_client, sync_engine)
    form = {**_form(csrf, contains="noisy"), "previewed": "1", "severity": ["info", "debug"]}
    r = await admin_client.post("/log-rules/save", data=form)
    assert r.status_code == 303
    [rule] = _rules(sync_engine)
    assert rule.severities == ["info", "debug"]
    assert rules_file.read_text().splitlines()[1] == "\tinfo,debug\tnoisy"


async def test_edit_and_delete(admin_client, sync_engine, rules_file, queued):
    csrf = await _signed_in(admin_client, sync_engine)
    with Session(sync_engine) as db:
        rule = LogRule(action="quiet", contains="closed fifo", service="nuc:docker.service")
        db.add(rule)
        db.commit()
        rid = rule.id
    page = await admin_client.get(f"/log-rules/{rid}/edit")
    assert 'value="closed fifo"' in page.text
    form = {**_form(csrf, action="drop", contains="closed fifo", service="nuc:docker.service"),
            "rule_id": str(rid), "previewed": "1"}  # fmt: skip
    r = await admin_client.post("/log-rules/save", data=form)
    assert r.status_code == 303
    [rule] = _rules(sync_engine)
    assert rule.id == rid and rule.action == "drop"
    assert "nuc:docker.service\t\tclosed fifo" in rules_file.read_text()
    assert queued == ["queued"]
    r = await admin_client.post(f"/log-rules/{rid}/delete", data={"csrf": csrf})
    assert r.status_code == 303
    assert _rules(sync_engine) == []
    assert rules_file.read_text().splitlines()[1:] == []
    assert _audit(sync_engine) == ["admin.log_rule.delete", "admin.log_rule.update"]


async def test_a_quiet_rule_queues_nothing(admin_client, sync_engine, rules_file, queued):
    csrf = await _signed_in(admin_client, sync_engine)
    form = {**_form(csrf, action="quiet", contains="harmless"), "previewed": "1"}
    assert (await admin_client.post("/log-rules/save", data=form)).status_code == 303
    assert queued == []
    assert rules_file.read_text().splitlines()[1:] == []


async def test_changes_need_the_csrf_token(admin_client, sync_engine, rules_file):
    await _signed_in(admin_client, sync_engine)
    form = {**_form("wrong", contains="noisy"), "previewed": "1"}
    r = await admin_client.post("/log-rules/save", data=form)
    assert r.status_code in (400, 403)
    assert _rules(sync_engine) == []


async def test_new_rule_form_takes_a_line_from_the_logs_page(admin_client, sync_engine):
    await _signed_in(admin_client, sync_engine)
    r = await admin_client.get("/log-rules/new?service=worker&contains=%22quoted%22+text")
    assert 'value="&#34;quoted&#34; text"' in r.text or 'value="&quot;quoted&quot; text"' in r.text
    assert re.search(r'<option value="worker" selected', r.text)
    assert csrf_from(r.text)


async def test_the_watcher_rewrites_a_lost_rules_file(admin_client, sync_engine, rules_file):
    from app.admin import health_watch

    with Session(sync_engine) as db:
        db.add(LogRule(action="drop", contains="[UFW ", service="nuc:kernel"))
        db.commit()
    assert not rules_file.exists()
    health_watch.rewrite_rules_file()
    assert rules_file.read_text().splitlines()[1:] == ["nuc:kernel\t\t[ufw "]
