"""Requests by IP: what a message's sender was doing, from the edge's log (tracker row 123)."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.orm import Session

from app.models import DeveloperMessage
from tests.integration.admin_helpers import admin_sign_in, make_admin
from tests.integration.logs_helpers import add_line, create_logs_db, drop_logs_db

NOW = datetime.now(UTC)
DB = "requests_by_ip_test"
URL = "/logs/requests"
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


def _request(
    url, path, ip=IP, ago=timedelta(minutes=5), status=200, service="edge", msg="handled request"
) -> None:
    line = {
        "level": "info",
        "msg": msg,
        "request": {
            "client_ip": ip,
            "method": "GET",
            "host": "perfectday-api.andrewlass.com",
            "uri": path,
            "headers": {"User-Agent": ["SECRET-HEADER"]},
        },
        "status": status,
    }
    add_line(url, NOW - ago, service, "info", json.dumps(line, separators=(",", ":")))


def _message(sync_engine, ip=IP, ago=timedelta(0)) -> uuid.UUID:
    fam = make_admin(sync_engine, email="sender@example.com", is_admin=False)
    mid = uuid.uuid4()
    with Session(sync_engine) as db:
        db.add(
            DeveloperMessage(
                id=mid,
                user_id=fam,
                callback_email="me@example.org",
                body="Hi",
                created_at=NOW - ago,
                sender_ip=ip,
            )  # fmt: skip
        )
        db.commit()
    return mid


async def _search(client, csrf, **form):
    return await client.post(URL, data={"csrf": csrf, "ip": IP, **form})


async def test_signed_out_goes_to_sign_in(admin_client):
    assert (await admin_client.get(URL)).headers["location"].endswith("/login")
    assert (await _search(admin_client, "x")).headers["location"].endswith("/login")


async def test_a_message_opens_its_senders_requests(admin_client, sync_engine, logs_url):
    make_admin(sync_engine)
    mid = _message(sync_engine, ago=timedelta(hours=3))
    _request(logs_url, "/v1/before?secret=1", ago=timedelta(hours=3, minutes=10), status=502)
    _request(logs_url, "/v1/developer-messages", ago=timedelta(hours=3) - timedelta(seconds=2))
    _request(logs_url, "/v1/too-early", ago=timedelta(hours=5))
    _request(logs_url, "/v1/too-late", ago=timedelta(hours=2))
    _request(logs_url, "/v1/someone-else", ip="203.0.113.70", ago=timedelta(hours=3, minutes=10))
    await admin_sign_in(admin_client)

    mailbox = (await admin_client.get("/mailbox")).text
    assert f'href="{URL}?message={mid}"' in mailbox
    html = (await admin_client.get(f"{URL}?message={mid}")).text

    for text in ("/v1/before", "502", "GET", "perfectday-api.andrewlass.com", IP):
        assert text in html, text
    assert "/v1/developer-messages" in html  # the message itself, logged just after
    assert html.index("/v1/developer-messages") < html.index("/v1/before")  # newest first
    for absent in ("too-early", "too-late", "someone-else", "secret=1", "SECRET-HEADER"):
        assert absent not in html, absent


async def test_search_by_typing_an_address(admin_client, sync_engine, logs_url):
    make_admin(sync_engine)
    _request(logs_url, "/v1/recent", ago=timedelta(minutes=5))
    _request(logs_url, "/v1/yesterday", ago=timedelta(hours=20))
    csrf = await admin_sign_in(admin_client)

    hour = (await _search(admin_client, csrf, ip=f" {IP} ")).text
    day = (await _search(admin_client, csrf, hours="24")).text
    until = f"{NOW - timedelta(hours=19, minutes=30):%Y-%m-%dT%H:%M}"
    earlier = (await _search(admin_client, csrf, until=until)).text

    assert "/v1/recent" in hour and "/v1/yesterday" not in hour
    assert "/v1/recent" in day and "/v1/yesterday" in day
    assert "/v1/recent" not in earlier and "/v1/yesterday" in earlier


async def test_an_ipv6_address_is_found_however_it_is_typed(admin_client, sync_engine, logs_url):
    make_admin(sync_engine)
    _request(logs_url, "/v1/six", ip="2001:db8::1")
    csrf = await admin_sign_in(admin_client)

    r = await _search(admin_client, csrf, ip="2001:0DB8:0:0:0:0:0:1")

    assert "/v1/six" in r.text


async def test_only_the_edge_and_only_request_lines(admin_client, sync_engine, logs_url):
    make_admin(sync_engine)
    _request(logs_url, "/v1/from-api", service="api")
    add_line(logs_url, NOW, "edge", "error", f'not json "client_ip":"{IP}" {{')
    add_line(logs_url, NOW, "edge", "error", f'{{"request":"odd","x":{{"client_ip":"{IP}"}}}}')
    csrf = await admin_sign_in(admin_client)

    r = await _search(admin_client, csrf)

    assert r.status_code == 200
    assert "/v1/from-api" not in r.text
    assert "No requests" in r.text


@pytest.mark.parametrize("ip", ["", "not an address", "203.0.113", "<script>x</script>"])
async def test_a_bad_address_is_refused(admin_client, sync_engine, logs_url, ip):
    make_admin(sync_engine)
    csrf = await admin_sign_in(admin_client)

    r = await _search(admin_client, csrf, ip=ip)

    assert r.status_code == 400
    assert "isn't an IP address" in r.text
    assert "<script>x" not in r.text


async def test_odd_times_and_hours_are_ignored_or_refused(admin_client, sync_engine, logs_url):
    make_admin(sync_engine)
    _request(logs_url, "/v1/recent")
    csrf = await admin_sign_in(admin_client)

    assert "/v1/recent" in (await _search(admin_client, csrf, hours="99999")).text  # 1 hour
    bad = await _search(admin_client, csrf, until="yesterday")
    edge = await _search(admin_client, csrf, until="0001-01-01T00:00", hours="168")

    assert (bad.status_code, edge.status_code) == (400, 400)


async def test_paths_are_escaped(admin_client, sync_engine, logs_url):
    make_admin(sync_engine)
    _request(logs_url, "/<script>x</script>")
    csrf = await admin_sign_in(admin_client)

    r = await _search(admin_client, csrf)

    assert "&lt;script&gt;x" in r.text
    assert "<script>x" not in r.text


async def test_a_long_list_is_cut_and_says_so(admin_client, sync_engine, logs_url, monkeypatch):
    monkeypatch.setattr("app.admin.requests_by_ip.LIMIT", 2)
    make_admin(sync_engine)
    for i in range(3):
        _request(logs_url, f"/v1/n{i}", ago=timedelta(minutes=i + 1))
    csrf = await admin_sign_in(admin_client)

    html = (await _search(admin_client, csrf)).text

    assert "/v1/n0" in html and "/v1/n1" in html and "/v1/n2" not in html
    assert "Only the newest 2 are shown" in html
    # The last one shown is the time to search up to for the rest.
    assert (
        f"{NOW - timedelta(minutes=2):%Y-%m-%d %H:%M}" in html.split("Only the newest 2")[1][:200]
    )


async def test_a_message_without_an_ip_or_gone(admin_client, sync_engine, logs_url):
    make_admin(sync_engine)
    mid = _message(sync_engine, ip=None)
    await admin_sign_in(admin_client)

    assert f"{URL}?message=" not in (await admin_client.get("/mailbox")).text
    for which in (mid, uuid.uuid4(), "junk"):
        r = await admin_client.get(f"{URL}?message={which}")
        assert r.status_code == 200, which
        assert "has no IP address" in r.text


async def test_search_without_csrf_is_refused(admin_client, sync_engine, logs_url):
    make_admin(sync_engine)
    await admin_sign_in(admin_client)
    assert (await _search(admin_client, "wrong")).status_code == 403


async def test_no_logs_database_or_one_that_is_down(admin_client, sync_engine):
    from app.admin import logs as admin_logs
    from app.admin.config import get_admin_settings

    make_admin(sync_engine)
    csrf = await admin_sign_in(admin_client)
    assert "aren't collected here" in (await _search(admin_client, csrf)).text

    get_admin_settings().logs_database_url = "postgresql://nobody:x@127.0.0.1:1/none"
    try:
        r = await _search(admin_client, csrf)
        assert r.status_code == 200
        assert "Can't read the logs" in r.text
    finally:
        admin_logs.reset_logs_engines()


async def test_the_logs_page_links_here(admin_client, sync_engine, logs_url):
    make_admin(sync_engine)
    await admin_sign_in(admin_client)
    assert f'href="{URL}"' in (await admin_client.get("/logs")).text


async def test_a_request_that_failed_at_the_edge_is_listed_once(
    admin_client, sync_engine, logs_url, monkeypatch
):
    """Caddy writes an error line and then the request's own line; both hold the request."""
    monkeypatch.setattr("app.admin.requests_by_ip.LIMIT", 2)
    make_admin(sync_engine)
    for minutes, path in ((1, "/v1/down"), (2, "/v1/fine")):
        _request(logs_url, path, ago=timedelta(minutes=minutes), status=502)
        if path == "/v1/down":
            refused = "dial tcp 172.18.0.5:8000: connect: connection refused"
            _request(logs_url, path, ago=timedelta(minutes=minutes), status=502, msg=refused)
    csrf = await admin_sign_in(admin_client)

    html = (await _search(admin_client, csrf)).text

    assert html.count("/v1/down") == 1
    assert "/v1/fine" in html
    assert "Only the newest" not in html  # the error line doesn't use up the limit


async def test_up_to_takes_in_the_whole_minute(admin_client, sync_engine, logs_url):
    make_admin(sync_engine)
    minute = (NOW - timedelta(minutes=10)).replace(second=0, microsecond=0)
    _request(logs_url, "/v1/in-that-minute", ago=NOW - minute - timedelta(seconds=30))
    _request(logs_url, "/v1/the-next", ago=NOW - minute - timedelta(seconds=61))
    csrf = await admin_sign_in(admin_client)

    html = (await _search(admin_client, csrf, until=f"{minute:%Y-%m-%dT%H:%M}")).text

    assert "/v1/in-that-minute" in html
    assert "/v1/the-next" not in html
    assert f'value="{minute:%Y-%m-%dT%H:%M}"' in html  # the form keeps what was picked


async def test_nothing_found_says_why_that_can_be(admin_client, sync_engine, logs_url):
    make_admin(sync_engine)
    csrf = await admin_sign_in(admin_client)

    html = (await _search(admin_client, csrf)).text

    assert "No requests" in html
    assert "changes address" in html


async def test_a_mistyped_address_can_be_corrected(admin_client, sync_engine, logs_url):
    make_admin(sync_engine)
    csrf = await admin_sign_in(admin_client)

    r = await _search(admin_client, csrf, ip="203.0.113.", hours="24")

    assert r.status_code == 400
    assert 'value="203.0.113."' in r.text
    assert '<option value="24" selected>' in r.text
