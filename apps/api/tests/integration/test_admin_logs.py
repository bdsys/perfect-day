"""The admin panel's Logs page (tracker row 115): problems first by default (critical
and error, last 24 hours), filters in the address, older pages by time, and a page
that still loads when the logs can't be read."""

from __future__ import annotations

import html as html_lib
import json
import re
from datetime import UTC, datetime, timedelta

import pytest

from tests.integration.admin_helpers import admin_sign_in, make_admin
from tests.integration.logs_helpers import add_line, create_logs_db, drop_logs_db

admin_client_signed = admin_sign_in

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
    html2 = await _page(admin_client, m.group(1).replace("&amp;", "&")[len("/logs") :])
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


# Row 117: live refresh, colours by age, known lines, the side panel's record ---------


def _quiet(sync_engine, contains: str, service: str = "") -> None:
    from sqlalchemy.orm import Session

    from app.models import LogRule

    with Session(sync_engine) as db:
        db.add(LogRule(action="quiet", contains=contains, service=service))
        db.commit()


async def test_rows_after_returns_only_newer_lines(admin_client, sync_engine, logs_url):
    add_line(logs_url, NOW - timedelta(minutes=10), "api", "error", "old error")
    add_line(logs_url, NOW - timedelta(minutes=2), "api", "error", "new error")
    make_admin(sync_engine)
    await admin_client_signed(admin_client)
    after = (NOW - timedelta(minutes=10)).isoformat()
    r = await admin_client.get("/logs/rows", params={"after": after})
    assert r.status_code == 200
    assert "new error" in r.text
    assert "old error" in r.text, "same-time lines come back; the page skips ones it has"
    r = await admin_client.get(
        "/logs/rows", params={"after": (NOW - timedelta(minutes=5)).isoformat()}
    )
    assert "new error" in r.text and "old error" not in r.text
    assert "<html" not in r.text, "rows only, not a whole page"


async def test_rows_after_keeps_the_filters(admin_client, sync_engine, logs_url):
    add_line(logs_url, NOW - timedelta(minutes=2), "api", "info", "routine")
    add_line(logs_url, NOW - timedelta(minutes=1), "worker", "error", "worker error")
    make_admin(sync_engine)
    await admin_client_signed(admin_client)
    after = (NOW - timedelta(minutes=5)).isoformat()
    r = await admin_client.get("/logs/rows", params={"after": after, "service": "api"})
    assert r.status_code == 200
    assert "worker error" not in r.text and "routine" not in r.text


async def test_rows_carry_severity_age_key_and_record(admin_client, sync_engine, logs_url):
    now = datetime.now(UTC)  # not the module's NOW: a full run takes an hour, and age matters
    add_line(
        logs_url,
        now - timedelta(minutes=1),
        "api",
        "critical",
        "fresh </td><script>alert(1)</script>",
    )
    add_line(logs_url, now - timedelta(hours=10), "api", "error", "older 'quoted' error")
    make_admin(sync_engine)
    await admin_client_signed(admin_client)
    html = await _page(admin_client)
    assert re.search(r'<tr class="sev-critical age-0[^"]*"', html)
    assert re.search(r'<tr class="sev-error age-4[^"]*"', html)
    assert 'data-key="' in html and 'data-time="' in html
    assert "<script>alert(1)" not in html
    m = re.search(r"data-record='([^']*)'", html)
    assert m, "the whole record rides on the row for the side panel"
    record = json.loads(html_lib.unescape(m.group(1)))
    assert record["data"]["service"] == "api" and record["tag"] == "perfect-day/api"
    assert '<script src="/static/logs.js"' in html
    assert "<script>" not in html.replace("<script>alert", ""), "no inline script (CSP)"


async def test_the_page_says_whether_it_refreshes(admin_client, sync_engine, logs_url):
    add_line(logs_url, NOW - timedelta(minutes=1), "api", "error", "x")
    make_admin(sync_engine)
    await admin_client_signed(admin_client)
    assert 'data-live="1"' in await _page(admin_client)
    older = await _page(admin_client, "?before=" + NOW.isoformat().replace("+", "%2B"))
    assert 'data-live="0"' in older


async def test_quiet_lines_are_tagged_known_and_can_be_hidden(admin_client, sync_engine, logs_url):
    add_line(
        logs_url,
        NOW - timedelta(minutes=2),
        "nuc:docker.service",
        "error",
        "error unmounting container abc",
    )
    add_line(logs_url, NOW - timedelta(minutes=1), "api", "error", "a real error")
    _quiet(sync_engine, "unmounting container", "nuc:docker.service")
    make_admin(sync_engine)
    await admin_client_signed(admin_client)
    html = await _page(admin_client)
    assert "error unmounting container abc" in html and "a real error" in html
    rows = re.findall(r"<tr [^>]*>.*?</tr>", html, re.S)
    docker = [r for r in rows if "nuc:docker.service" in r]
    real = [r for r in rows if "a real error" in r]
    assert len(docker) == 1 and "is-known" in docker[0] and 'class="known"' in docker[0]
    assert len(real) == 1 and "is-known" not in real[0]
    hidden = await _page(admin_client, "?hide_known=1")
    assert "error unmounting container abc" not in hidden and "a real error" in hidden
    assert 'name="hide_known" value="1" checked' in hidden


async def test_the_error_count_leaves_known_lines_out(admin_client, sync_engine, logs_url):
    from app.admin.logs import error_summary, logs_engine
    from app.services.log_rules import Rule

    add_line(
        logs_url,
        NOW - timedelta(minutes=2),
        "nuc:docker.service",
        "error",
        "error unmounting container abc",
    )
    add_line(logs_url, NOW - timedelta(minutes=1), "api", "error", "a real error")
    quiet = [Rule("quiet", "unmounting container", "nuc:docker.service")]
    count, newest = error_summary(logs_engine(), timedelta(hours=1), NOW)
    assert count == 2 and newest == NOW - timedelta(minutes=1)
    count, newest = error_summary(logs_engine(), timedelta(hours=1), NOW, quiet=quiet)
    assert count == 1 and newest == NOW - timedelta(minutes=1)


async def test_newest_skips_quiet_lines(admin_client, sync_engine, logs_url):
    """Row 120: a quiet line newer than every counted one doesn't make the item look fresh."""
    from app.admin.logs import error_summary, logs_engine
    from app.services.log_rules import Rule

    add_line(logs_url, NOW - timedelta(hours=2), "api", "error", "a real error")
    add_line(
        logs_url,
        NOW - timedelta(minutes=1),
        "nuc:docker.service",
        "error",
        "error unmounting container abc",
    )
    quiet = [Rule("quiet", "unmounting container", "nuc:docker.service")]
    assert error_summary(logs_engine(), timedelta(hours=24), NOW, quiet=quiet) == (
        1,
        NOW - timedelta(hours=2),
    )


async def test_no_errors_means_no_newest(admin_client, sync_engine, logs_url):
    from app.admin.logs import error_summary, logs_engine

    add_line(logs_url, NOW - timedelta(minutes=1), "api", "info", "fine")
    assert error_summary(logs_engine(), timedelta(hours=24), NOW) == (0, None)


async def test_home_page_count_uses_the_quiet_rules(admin_client, sync_engine, logs_url):
    add_line(
        logs_url,
        NOW - timedelta(minutes=2),
        "nuc:docker.service",
        "error",
        "error unmounting container abc",
    )
    _quiet(sync_engine, "unmounting container", "nuc:docker.service")
    make_admin(sync_engine)
    await admin_client_signed(admin_client)
    home = (await admin_client.get("/")).text
    assert "in the last 24 hours" not in home


async def test_home_page_shows_an_error_three_hours_old(admin_client, sync_engine, logs_url):
    """Row 120: errors over 24 hours, amber once the newest is over an hour old."""
    now = datetime.now(UTC)  # the home page reads the real clock
    add_line(logs_url, now - timedelta(hours=3), "api", "error", "old error")
    add_line(logs_url, now - timedelta(hours=25), "api", "error", "too old")
    make_admin(sync_engine)
    await admin_client_signed(admin_client)
    home = (await admin_client.get("/")).text
    one_li = r"<li[^>]*>(?:(?!</li>).)*in the last 24 hours(?:(?!</li>).)*</li>"
    item = re.search(one_li, home, re.S)
    assert item, home
    assert "1 error in the last 24 hours (newest 3 h ago)" in item.group(0)
    assert "warning" in item.group(0) and "problem" not in item.group(0)
    link = "/logs?since=24h&amp;severity=critical&amp;severity=error&amp;hide_known=1"
    assert f'href="{link}"' in item.group(0)


async def test_the_page_links_to_the_rules(admin_client, sync_engine, logs_url):
    make_admin(sync_engine)
    await admin_client_signed(admin_client)
    assert 'href="/log-rules"' in await _page(admin_client)


async def test_the_page_offers_refresh_choices_and_a_bar(admin_client, sync_engine, logs_url):
    """Row 120: 10 s, 30 s, 1 min, 5 min, and a bar to the next refresh."""
    make_admin(sync_engine)
    await admin_client_signed(admin_client)
    html = await _page(admin_client)
    choice = re.search(r'<select id="log-every">(.*?)</select>', html, re.S)
    assert choice, html
    values = re.findall(r'<option value="(\d+)"[^>]*>([^<]+)</option>', choice.group(1))
    assert values == [("10", "10 s"), ("30", "30 s"), ("60", "1 min"), ("300", "5 min")]
    assert '<progress id="log-next" max="10" value="0"' in html
    # The text inside <progress> is only for browsers without one: the name is this.
    assert re.search(r'<progress id="log-next"[^>]* aria-label="Time to the next refresh"', html)


async def test_the_older_link_waits_hidden_until_the_page_trims_rows(
    admin_client, sync_engine, logs_url
):
    """The refresh drops the oldest rows past 500 (static/logs.js) and points this link at
    them, so it is on every page that refreshes, hidden while nothing is older."""
    add_line(logs_url, NOW - timedelta(minutes=1), "api", "error", "only one")
    make_admin(sync_engine)
    await admin_client_signed(admin_client)
    assert '<p id="log-older" hidden><a href="/logs">Older</a></p>' in await _page(admin_client)
    for i in range(105):
        add_line(logs_url, NOW - timedelta(minutes=i + 2), "api", "error", f"line {i:03d}.")
    assert re.search(
        r'<p id="log-older"><a href="/logs\?[^"]*before=[^"]+">Older</a></p>',
        await _page(admin_client),
    )
