"""The Web firewall page and command: what CrowdSec matched (tracker row 161)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from tests.integration.admin_helpers import admin_sign_in, make_admin
from tests.integration.logs_helpers import add_line, create_logs_db, drop_logs_db

NOW = datetime.now(UTC)
DB = "firewall_test"
IP = "203.0.113.7"


@pytest.fixture
def logs_url(db_url_sync, admin_client):
    from app.admin import logs as admin_logs
    from app.admin.config import get_admin_settings

    url = create_logs_db(db_url_sync, DB)
    get_admin_settings().logs_database_url = url
    yield url
    admin_logs.reset_logs_engines()
    drop_logs_db(db_url_sync, DB)


def _match(url, path, ago=timedelta(minutes=5), mode="watching", rules=None, why=None, **extra):
    """A line as deploy/crowdsec/firewall-log.yaml writes it: lists as JSON inside strings."""
    line = {
        "pd": "firewall",
        "mode": mode,
        "ip": IP,
        "path": json.dumps([path]),
        "method": '["POST"]',
        "rules": json.dumps(rules or ["native_rule:942100"]),
        "why": json.dumps(why or ["SQL Injection Attack Detected via libinjection"]),
        **extra,
    }
    add_line(url, NOW - ago, "crowdsec", "info", json.dumps(line, separators=(",", ":")))


async def test_signed_out_goes_to_sign_in(admin_client):
    assert (await admin_client.get("/firewall")).headers["location"].endswith("/login")


async def test_shows_matches_newest_first(admin_client, sync_engine, logs_url):
    make_admin(sync_engine)
    _match(logs_url, "/v1/older", ago=timedelta(hours=2))
    _match(logs_url, "/v1/newer", mode="blocking", why=["<b>XSS</b>"], rules=["native_rule:941100"])
    _match(logs_url, "/v1/last-week", ago=timedelta(days=3))
    add_line(logs_url, NOW, "crowdsec", "info", 'level=info msg="WAF block: not-a-match-line"')
    add_line(logs_url, NOW, "web", "info", '{"pd":"firewall","path":"[\\"/another-service\\"]"}')
    add_line(logs_url, NOW, "crowdsec", "info", '{"pd":"firewall","path":"broken')
    await admin_sign_in(admin_client)

    html = (await admin_client.get("/firewall")).text
    assert html.index("/v1/newer") < html.index("/v1/older")
    for text in ("Blocked", "Only watching", "SQL Injection Attack Detected", "942100", IP):
        assert text in html, text
    assert "&lt;b&gt;XSS&lt;/b&gt;" in html and "<b>XSS</b>" not in html
    for absent in ("last-week", "not-a-match-line", "another-service", "broken"):
        assert absent not in html, absent
    assert "/v1/last-week" in (await admin_client.get("/firewall?since=7d")).text
    assert 'href="/firewall"' in html  # in the menu


async def test_says_when_there_is_nothing(admin_client, sync_engine, logs_url):
    make_admin(sync_engine)
    await admin_sign_in(admin_client)
    assert "No request matched a rule" in (await admin_client.get("/firewall?since=nonsense")).text


async def test_the_command_reads_the_same_rows(logs_url, capsys):
    from app.admin import firewall

    _match(logs_url, "/v1/newer")
    _match(logs_url, "/v1/old", ago=timedelta(days=3))
    assert firewall.main(["--since", "24h", "--json"], logs_url) == 0
    rows = [json.loads(x) for x in capsys.readouterr().out.splitlines()]
    assert [r["path"] for r in rows] == ["/v1/newer"]
    assert rows[0]["blocked"] is False and rows[0]["rules"] == ["942100"]
    assert firewall.main(["--since", "7d"], logs_url) == 0
    out = capsys.readouterr().out
    assert "would have blocked" in out and "/v1/old" in out
    assert firewall.main([], "") == 1  # no logs database here


async def test_the_logs_page_reads_plainly(admin_client, sync_engine, logs_url):
    make_admin(sync_engine)
    request = {"method": "POST", "host": "perfectday-api.andrewlass.com", "uri": "/v1/entries?x=1"}
    edge = {"msg": "handled request", "request": request, "status": 403, "duration": 0.0123}
    add_line(logs_url, NOW, "edge", "info", json.dumps(edge))
    _match(logs_url, "/v1/matched")
    add_line(logs_url, NOW, "edge", "info", '{"msg":"handled request","request":"odd"}')
    await admin_sign_in(admin_client)
    html = (await admin_client.get("/logs?severity=info")).text
    assert "403 · POST perfectday-api.andrewlass.com/v1/entries · 12 ms" in html
    assert "Would have blocked · POST /v1/matched · SQL Injection Attack Detected" in html
    assert "x=1" in html  # the whole line is still there, in the row's details
