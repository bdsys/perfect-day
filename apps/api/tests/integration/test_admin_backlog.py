"""The admin panel's Backlog page and its card on the home page (tracker row 171)."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.admin import backlog_source
from app.admin.backlog_files import Item, render_item
from app.admin.status_store import BACKLOG, BACKLOG_LIVE, BACKLOG_PRS, get_status, set_status
from app.models import AdminStatus
from tests.integration.admin_helpers import admin_sign_in, make_admin

REPO = "bdsys/perfect-day"
SCRIPT = "<script>alert(1)</script>"


def item(item_id: str, state: str, **kw) -> Item:
    values = {
        "title": f"Title {item_id}",
        "waits_on": "",
        "due": None,
        "size": "",
        "prs": (),
        "updated": datetime.now(UTC).replace(microsecond=0),
        "body": f"Text {item_id}",
        **kw,
    }
    return Item(id=item_id, state=state, **values)


@pytest.fixture
def repo_set(admin_client, monkeypatch):
    from app.admin.config import get_admin_settings

    monkeypatch.setenv("ADMIN_BACKLOG_REPO", REPO)
    get_admin_settings.cache_clear()
    yield
    get_admin_settings.cache_clear()


def store(sync_engine, *items: Item, order: str = "", age: timedelta = timedelta(minutes=3)):
    files = {f"items/{i.id}.md": render_item(i) for i in items} | {"order.md": order}
    now = datetime.now(UTC)
    at = (now - age).isoformat()
    with Session(sync_engine) as db:
        set_status(db, BACKLOG, {"fetched_at": at, "files": files}, now)
        set_status(db, BACKLOG_PRS, {"fetched_at": at, "prs": []}, now)
        db.commit()


async def signed_in(admin_client, sync_engine) -> None:
    make_admin(sync_engine)
    await admin_sign_in(admin_client)


async def test_needs_sign_in(admin_client, sync_engine, repo_set):
    store(sync_engine, item("160", "ready"))
    for path in ("/backlog", "/backlog/160"):
        r = await admin_client.get(path)
        assert (r.status_code, r.headers["location"]) == (303, "/login")


async def test_page_sections_in_order(admin_client, sync_engine, repo_set):
    await signed_in(admin_client, sync_engine)
    store(
        sync_engine,
        item("161", "building"),
        item("150", "waiting", waits_on="Andrew"),
        item("58", "ready", due=datetime.now(UTC).date()),
        item("85", "idea"),
        item("28", "done"),
        order="161\n150\n",
    )
    r = await admin_client.get("/backlog")
    assert r.status_code == 200
    headings = re.findall(r"<h2>([^<]+)</h2>", r.text)
    assert headings == [
        "Wait for you",
        "Need attention",
        "In order",
        "Everything else",
        "Last changes",
    ]
    for item_id in ("161", "150", "58", "85", "28"):
        assert f'href="/backlog/{item_id}"' in r.text
    folded = re.search(r"<details>.*?</details>", r.text, re.S)
    assert folded and "Title 28" in folded[0] and "Title 85" not in folded[0]
    assert "<details open" not in r.text
    assert "3 min ago" in r.text


async def test_the_menu_has_a_backlog_link(admin_client, sync_engine, repo_set):
    await signed_in(admin_client, sync_engine)
    assert '<a href="/backlog">Backlog</a>' in (await admin_client.get("/logs")).text


async def test_item_page(admin_client, sync_engine, repo_set):
    await signed_in(admin_client, sync_engine)
    store(sync_engine, item("160", "ready", prs=(365, 381), waits_on="153"), item("153", "live"))
    r = await admin_client.get("/backlog/160")
    assert r.status_code == 200
    assert "Title 160" in r.text and "Text 160" in r.text
    for number in (365, 381):
        assert f'href="https://github.com/{REPO}/pull/{number}"' in r.text
    assert f'href="https://github.com/{REPO}/commits/backlog/items/160.md"' in r.text
    assert 'href="/backlog/153"' in r.text


async def test_text_cannot_run(admin_client, sync_engine, repo_set):
    await signed_in(admin_client, sync_engine)
    store(sync_engine, item("160", "building", title=SCRIPT, body=SCRIPT), order="160\n")
    for path in ("/backlog", "/backlog/160", "/"):
        r = await admin_client.get(path)
        assert SCRIPT not in r.text
    assert "&lt;script&gt;" in (await admin_client.get("/backlog/160")).text


async def test_unknown_or_odd_id_is_404(admin_client, sync_engine, repo_set):
    await signed_in(admin_client, sync_engine)
    store(sync_engine, item("160", "ready"))
    for path in ("/backlog/9999", "/backlog/..%2Forder", "/backlog/order"):
        assert (await admin_client.get(path)).status_code == 404


async def test_a_broken_item_has_a_page_that_says_so(admin_client, sync_engine, repo_set):
    await signed_in(admin_client, sync_engine)
    now = datetime.now(UTC)
    files = {"items/7.md": "title: x\nstate: nonsense\n\nStill here"}
    with Session(sync_engine) as db:
        set_status(db, BACKLOG, {"fetched_at": now.isoformat(), "files": files}, now)
        db.commit()
    assert "state" in (await admin_client.get("/backlog")).text
    r = await admin_client.get("/backlog/7")
    assert r.status_code == 200
    assert "Still here" in r.text


async def test_not_read_here(admin_client, sync_engine):
    await signed_in(admin_client, sync_engine)
    r = await admin_client.get("/backlog")
    assert r.status_code == 200
    assert "The backlog isn&#39;t read on this computer." in r.text
    assert ">Backlog<" not in (await admin_client.get("/")).text.split("</header>")[1]


async def test_no_copy_yet(admin_client, sync_engine, repo_set):
    await signed_in(admin_client, sync_engine)
    r = await admin_client.get("/backlog")
    assert r.status_code == 200
    assert "Nothing has been read from GitHub yet." in r.text
    assert (await admin_client.get("/")).status_code == 200


async def test_old_copy_says_so(admin_client, sync_engine, repo_set):
    await signed_in(admin_client, sync_engine)
    store(sync_engine, item("160", "ready"), age=timedelta(hours=2, minutes=5))
    r = await admin_client.get("/backlog")
    assert re.search(
        r'class="[^"]*warning[^"]*">[^<]*125 min ago|class="[^"]*warning[^"]*">[^<]*2 h ago', r.text
    )


async def test_a_stored_copy_that_makes_no_sense_breaks_nothing(
    admin_client, sync_engine, repo_set
):
    await signed_in(admin_client, sync_engine)
    now = datetime.now(UTC)
    with Session(sync_engine) as db:
        set_status(db, BACKLOG, {"files": "?"}, now)
        set_status(db, BACKLOG_PRS, {"prs": [{"number": "x"}]}, now)
        db.commit()
    for path in ("/", "/backlog"):
        assert (await admin_client.get(path)).status_code == 200


async def test_home_card_and_attention_stay_apart(admin_client, sync_engine, repo_set):
    await signed_in(admin_client, sync_engine)
    store(
        sync_engine,
        item("161", "building", updated=datetime.now(UTC) - timedelta(days=9)),
        item("150", "waiting", waits_on="Andrew"),
        item("39", "waiting", waits_on="Andrew"),
    )
    text = (await admin_client.get("/")).text
    card = re.search(r'<section class="card backlog">.*?</section>', text, re.S)
    assert card
    assert "1 being built" in card[0]
    assert "2 wait for you" in card[0]
    assert "1 needs attention" in card[0]
    attention = re.search(r'<section class="attention">.*?</section>', text, re.S)
    assert attention and "Title 161" not in attention[0] and "Backlog" not in attention[0]


async def test_an_old_copy_of_the_pull_requests_says_so(admin_client, sync_engine, repo_set):
    """The two reads fail separately: without this the page looks current and isn't."""
    await signed_in(admin_client, sync_engine)
    store(sync_engine, item("160", "ready"))
    now = datetime.now(UTC)
    old = {"fetched_at": (now - timedelta(days=4)).isoformat(), "prs": []}
    with Session(sync_engine) as db:
        set_status(db, BACKLOG_PRS, old, now)
        db.commit()
    text = (await admin_client.get("/backlog")).text
    assert re.search(r'class="warning">Merged pull requests[^<]*4 days ago', text)
    card = re.search(
        r'<section class="card backlog">.*?</section>', (await admin_client.get("/")).text, re.S
    )
    assert card and "warning" in card[0] and "4 days ago" in card[0]

    with Session(sync_engine) as db:
        db.execute(delete(AdminStatus).where(AdminStatus.key == BACKLOG_PRS))
        db.commit()
    text = (await admin_client.get("/backlog")).text
    assert re.search(r'class="warning">Merged pull requests[^<]*never', text)


async def test_what_went_live_and_what_was_forgotten(admin_client, sync_engine, repo_set):
    await signed_in(admin_client, sync_engine)
    now = datetime.now(UTC)
    store(
        sync_engine,
        item("160", "building", updated=now - timedelta(hours=2)),
        item("77", "ready", updated=now - timedelta(days=45)),
        item("78", "waiting", updated=now - timedelta(days=31), waits_on="Andrew"),
    )
    text = (await admin_client.get("/backlog")).text  # release 1's copy: nothing remembered yet
    assert "which pull requests are live" in text

    merged = (now - timedelta(hours=3)).isoformat()
    prs = [
        {"number": 381, "title": "Headers (row 160)", "merged_at": merged, "sha": "s1"},
        {"number": 382, "title": f"{SCRIPT} (no row)", "merged_at": merged, "sha": "s2"},
    ]
    live = {"known": True, "at": {"381": (now - timedelta(hours=1)).isoformat()}}
    with Session(sync_engine) as db:
        set_status(db, BACKLOG_PRS, {"fetched_at": now.isoformat(), "prs": prs}, now)
        set_status(db, BACKLOG_LIVE, live, now)
        db.commit()
    text = (await admin_client.get("/backlog")).text
    assert "which pull requests are live" not in text
    assert "#381 went live after the last update" in text
    old = re.search(r"<details><summary>Not touched for 30 days \(2\).*?</details>", text, re.S)
    assert old and old[0].index("Title 77") < old[0].index("Title 78")
    no_row = re.search(r"<details><summary>[^<]*no row[^<]*\(1\).*?</details>", text, re.S)
    assert no_row and f'href="https://github.com/{REPO}/pull/382"' in no_row[0]
    assert SCRIPT not in text
    home = (await admin_client.get("/")).text
    assert "1 needs attention" in home and "2 not touched for 30 days" in home


async def test_the_panel_remembers_what_went_live(sync_engine, tmp_path, monkeypatch):
    """From the stored list and deploy-status.json to the stored memory, in the real database."""
    monkeypatch.setattr("app.admin.db.get_sync_engine", lambda: sync_engine)
    now = datetime.now(UTC).replace(microsecond=0)
    prs = [{"number": 7, "title": "A", "merged_at": now.isoformat(), "sha": "s7"}]
    with Session(sync_engine) as db:
        set_status(db, BACKLOG_PRS, {"fetched_at": now.isoformat(), "prs": prs}, now)
        db.commit()
    deploy = {"commit": "s7", "finished_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "result": "ok"}
    (tmp_path / "deploy-status.json").write_text(json.dumps(deploy))
    backlog_source._update_live_from_store(tmp_path)
    with Session(sync_engine) as db:
        assert get_status(db, BACKLOG_LIVE) == {"known": True, "at": {"7": now.isoformat()}}
