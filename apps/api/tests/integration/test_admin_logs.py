"""The admin panel's Logs page (tracker row 115): problems first by default (critical
and error, last 24 hours), filters in the address, older pages by time, and a page
that still loads when the logs can't be read."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from tests.integration.admin_helpers import admin_sign_in, make_admin
from tests.integration.logs_helpers import add_line, create_logs_db, drop_logs_db

NOW = datetime.now(UTC)
DB = "logs_page_test"


@pytest.fixture
def logs_url(db_url_sync, admin_client):
    from app.admin import logs as admin_logs
    from app.admin.config import get_admin_settings

    url = create_logs_db(db_url_sync, DB)
    get_admin_settings().logs_database_url = url
    yield url
    admin_logs.reset_logs_engines()
    drop_logs_db(db_url_sync, DB)


async def _page(client, query: str = "") -> str:
    r = await client.get("/logs" + query)
    assert r.status_code == 200
    return r.text


async def test_signed_out_admin_is_sent_to_sign_in(admin_client):
    r = await admin_client.get("/logs")
    assert r.status_code in (302, 303, 307)
    assert r.headers["location"].endswith("/login")


async def test_default_shows_critical_and_error_from_the_last_day_newest_first(
    admin_client, sync_engine, logs_url
):
    add_line(logs_url, NOW - timedelta(hours=2), "worker", "error", "older error")
    add_line(logs_url, NOW - timedelta(hours=1), "api", "critical", "newer critical")
    add_line(logs_url, NOW - timedelta(minutes=5), "api", "warning", "just a warning")
    add_line(logs_url, NOW - timedelta(minutes=4), "api", "info", "routine line")
    add_line(logs_url, NOW - timedelta(days=2), "api", "error", "error from two days ago")
    make_admin(sync_engine)
    await admin_sign_in(admin_client)
    html = await _page(admin_client)
    assert "newer critical" in html and "older error" in html
    assert html.index("newer critical") < html.index("older error")
    for hidden in ("just a warning", "routine line", "error from two days ago"):
        assert hidden not in html


async def test_severity_filter_shows_warnings(admin_client, sync_engine, logs_url):
    add_line(logs_url, NOW - timedelta(minutes=5), "api", "warning", "just a warning")
    add_line(logs_url, NOW - timedelta(minutes=4), "api", "error", "an error")
    make_admin(sync_engine)
    await admin_sign_in(admin_client)
    html = await _page(admin_client, "?severity=warning")
    assert "just a warning" in html and "an error" not in html


async def test_service_filter(admin_client, sync_engine, logs_url):
    add_line(logs_url, NOW - timedelta(minutes=5), "worker", "error", "worker trouble")
    add_line(logs_url, NOW - timedelta(minutes=4), "api", "error", "api trouble")
    make_admin(sync_engine)
    await admin_sign_in(admin_client)
    html = await _page(admin_client, "?service=worker")
    assert "worker trouble" in html and "api trouble" not in html


async def test_since_seven_days(admin_client, sync_engine, logs_url):
    add_line(logs_url, NOW - timedelta(days=3), "api", "error", "three days old")
    add_line(logs_url, NOW - timedelta(days=9), "api", "error", "nine days old")
    make_admin(sync_engine)
    await admin_sign_in(admin_client)
    html = await _page(admin_client, "?since=7d")
    assert "three days old" in html and "nine days old" not in html


async def test_unknown_filter_values_are_ignored(admin_client, sync_engine, logs_url):
    add_line(logs_url, NOW - timedelta(minutes=4), "api", "error", "an error")
    make_admin(sync_engine)
    await admin_sign_in(admin_client)
    html = await _page(admin_client, "?severity=nonsense&since=forever&service=%27%3Bdrop")
    assert "an error" in html


async def test_older_link_pages_by_time(admin_client, sync_engine, logs_url):
    for i in range(105):
        add_line(logs_url, NOW - timedelta(minutes=i + 1), "api", "error", f"line {i:03d}.")
    make_admin(sync_engine)
    await admin_sign_in(admin_client)
    html = await _page(admin_client)
    assert "line 000." in html and "line 099." in html and "line 100." not in html
    import re

    m = re.search(r'href="(/logs\?[^"]*before=[^"]+)"', html)
    assert m, "no Older link"
    html2 = await _page(admin_client, m.group(1).replace("&amp;", "&")[len("/logs"):])
    assert "line 100." in html2 and "line 104." in html2 and "line 099." not in html2


async def test_messages_are_escaped(admin_client, sync_engine, logs_url):
    add_line(logs_url, NOW - timedelta(minutes=1), "web", "error", "<script>alert(1)</script>")
    make_admin(sync_engine)
    await admin_sign_in(admin_client)
    html = await _page(admin_client)
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html


async def test_no_logs_database_says_logs_arent_collected(admin_client, sync_engine):
    from app.admin.config import get_admin_settings

    get_admin_settings().logs_database_url = ""
    make_admin(sync_engine)
    await admin_sign_in(admin_client)
    html = await _page(admin_client)
    assert "Logs aren&#39;t collected here" in html or "Logs aren't collected here" in html


async def test_logs_database_down_still_loads(admin_client, sync_engine):
    from app.admin import logs as admin_logs
    from app.admin.config import get_admin_settings

    get_admin_settings().logs_database_url = "postgresql://nobody:x@127.0.0.1:9/perfectday_logs"
    make_admin(sync_engine)
    await admin_sign_in(admin_client)
    html = await _page(admin_client)
    assert "read the logs" in html
    admin_logs.reset_logs_engines()


async def test_nav_links_to_logs(admin_client, sync_engine):
    make_admin(sync_engine)
    await admin_sign_in(admin_client)
    r = await admin_client.get("/")
    assert 'href="/logs"' in r.text


async def test_a_long_line_keeps_its_end(admin_client, sync_engine, logs_url):
    """A traceback in one JSON line ends with the actual error: folded, never cut."""
    long = "Traceback " + "x" * 5000 + " ValueError: THE-REAL-ERROR <b>"
    add_line(logs_url, NOW - timedelta(minutes=1), "api", "error", long)
    make_admin(sync_engine)
    await admin_sign_in(admin_client)
    html = await _page(admin_client)
    assert "ValueError: THE-REAL-ERROR &lt;b&gt;" in html
    assert "<details" in html
