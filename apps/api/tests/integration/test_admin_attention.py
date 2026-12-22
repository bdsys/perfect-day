"""Needs attention at the top of the admin home page (tracker row 115)."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

from app.admin.cards import Card
from tests.integration.admin_helpers import admin_sign_in, make_admin

NOW = datetime.now(UTC)


async def test_all_good_above_the_cards(admin_client, sync_engine, monkeypatch):
    from app.admin import pages

    monkeypatch.setattr(pages, "build_cards", lambda *a: [Card("Backups", "ok", NOW, [])])
    make_admin(sync_engine)
    await admin_sign_in(admin_client)
    html = (await admin_client.get("/")).text
    assert "Needs attention" in html and "All good" in html
    assert html.index("All good") < html.index("<h2>Backups</h2>")


async def test_worker_down_is_listed_with_its_since_time(admin_client, sync_engine):
    from app.admin import health_watch, sessions

    r = sessions.get_redis_sync()
    t = NOW - timedelta(minutes=3)
    health_watch.record(r, {"site:worker": ("problem", "Worker down")}, t)
    make_admin(sync_engine)
    await admin_sign_in(admin_client)
    html = (await admin_client.get("/")).text
    # No worker runs in tests: the probe fails.
    assert "Site: Worker is down." in html
    # Just after midnight UTC, "3 minutes ago" was yesterday and the page adds the date.
    assert re.search(rf"since ({t:%Y-%m-%d} )?{t:%H:%M} UTC", html)


async def test_watch_once_holds_the_lock(admin_client):
    from app.admin import health_watch, sessions

    r = sessions.get_redis_sync()
    calls = []
    probe = lambda: calls.append(1) or [Card("Backups", "ok", NOW, [])]  # noqa: E731
    assert health_watch.watch_once(r, "holder-a", probe, NOW) is True
    assert health_watch.watch_once(r, "holder-b", probe, NOW) is False
    assert calls == [1]
    assert health_watch.watch_once(r, "holder-a", probe, NOW) is True
    assert calls == [1, 1]


async def test_redis_down_still_renders_without_since(admin_client, sync_engine, monkeypatch):
    from app.admin import health_watch

    def broken(_r):
        raise ConnectionError("redis down")

    monkeypatch.setattr(health_watch, "_read_hash", broken)
    make_admin(sync_engine)
    await admin_sign_in(admin_client)
    r = await admin_client.get("/")
    assert r.status_code == 200
    box = r.text.split("Needs attention")[1].split("</section>")[0]
    assert "Site: Worker is down." in box and "since" not in box
