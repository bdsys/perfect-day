"""The admin Mailbox for families' messages (tracker row 111)."""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AuditLog, DeveloperMessage, Diary, OAuthToken, ScanRun, User
from tests.integration.admin_helpers import admin_sign_in, make_admin

NOW = datetime.now(UTC)


def _family(sync_engine, email: str, **kw) -> uuid.UUID:
    return make_admin(sync_engine, email=email, is_admin=False, **kw)


def _message(
    sync_engine, user_id, body="Hello", email="me@example.org", ago=timedelta(0), **sender
):
    with Session(sync_engine) as db:
        m = DeveloperMessage(
            id=uuid.uuid4(), user_id=user_id, callback_email=email, body=body,
            created_at=NOW - ago, **sender,
        )  # fmt: skip
        db.add(m)
        db.commit()
        return m.id


def _done_at(sync_engine, message_id):
    with Session(sync_engine) as db:
        return db.get(DeveloperMessage, message_id).done_at


async def test_signed_out_admin_is_sent_to_sign_in(admin_client):
    r = await admin_client.get("/mailbox")
    assert r.status_code in (302, 303, 307)
    assert r.headers["location"].endswith("/login")


async def test_mailbox_lists_open_messages_newest_first(admin_client, sync_engine):
    make_admin(sync_engine)
    fam = _family(sync_engine, "parent@example.com")
    _message(sync_engine, fam, body="Older question", ago=timedelta(hours=2))
    _message(sync_engine, fam, body="Newer question", email="reply@example.org")
    await admin_sign_in(admin_client)

    r = await admin_client.get("/mailbox")

    assert r.status_code == 200
    assert r.text.index("Newer question") < r.text.index("Older question")
    assert "parent@example.com" in r.text
    assert 'href="mailto:reply@example.org"' in r.text


async def test_message_text_is_escaped(admin_client, sync_engine):
    make_admin(sync_engine)
    fam = _family(sync_engine, "xss@example.com")
    _message(sync_engine, fam, body="<script>alert(1)</script>")
    await admin_sign_in(admin_client)

    r = await admin_client.get("/mailbox")

    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in r.text
    assert "<script>alert" not in r.text


async def test_mailto_is_encoded(admin_client, sync_engine):
    make_admin(sync_engine)
    fam = _family(sync_engine, "plus@example.com")
    _message(sync_engine, fam, email="a+b@example.com")
    await admin_sign_in(admin_client)

    r = await admin_client.get("/mailbox")

    assert 'href="mailto:a%2Bb@example.com"' in r.text


async def test_done_moves_the_message_and_lowers_the_count(admin_client, sync_engine):
    from app.admin.mailbox import open_message_count

    make_admin(sync_engine)
    fam = _family(sync_engine, "done@example.com")
    first = _message(sync_engine, fam, body="First one", ago=timedelta(hours=1))
    _message(sync_engine, fam, body="Second one")
    csrf = await admin_sign_in(admin_client)
    with Session(sync_engine) as db:
        assert open_message_count(db) == 2

    r = await admin_client.post(f"/mailbox/{first}/done", data={"csrf": csrf})

    assert r.status_code == 303
    assert r.headers["location"] == "/mailbox"
    assert _done_at(sync_engine, first) is not None
    with Session(sync_engine) as db:
        assert open_message_count(db) == 1
        audit = db.scalars(select(AuditLog).where(AuditLog.action == "admin.message.done")).one()
        assert audit.target_id == first
        assert "First one" not in str(audit.meta or "")
    page = (await admin_client.get("/mailbox")).text
    done_part = page[page.index("Done</h2>") :]
    assert "First one" in done_part


async def test_done_twice_keeps_the_first_time(admin_client, sync_engine):
    make_admin(sync_engine)
    fam = _family(sync_engine, "twice@example.com")
    mid = _message(sync_engine, fam)
    csrf = await admin_sign_in(admin_client)

    await admin_client.post(f"/mailbox/{mid}/done", data={"csrf": csrf})
    first = _done_at(sync_engine, mid)
    r = await admin_client.post(f"/mailbox/{mid}/done", data={"csrf": csrf})

    assert r.status_code == 303
    assert _done_at(sync_engine, mid) == first
    with Session(sync_engine) as db:
        assert (
            len(db.scalars(select(AuditLog).where(AuditLog.action == "admin.message.done")).all())
            == 1
        )


async def test_done_without_csrf_is_refused(admin_client, sync_engine):
    make_admin(sync_engine)
    fam = _family(sync_engine, "csrf@example.com")
    mid = _message(sync_engine, fam)
    await admin_sign_in(admin_client)

    r = await admin_client.post(f"/mailbox/{mid}/done", data={"csrf": "wrong"})

    assert r.status_code == 403
    assert _done_at(sync_engine, mid) is None


async def test_home_shows_the_new_message_count(admin_client, sync_engine):
    make_admin(sync_engine)
    await admin_sign_in(admin_client)
    assert "new message" not in (await admin_client.get("/")).text

    fam = _family(sync_engine, "count@example.com")
    _message(sync_engine, fam)
    one = (await admin_client.get("/")).text
    assert re.search(r'<a href="/mailbox">1 new message</a>', one)
    _message(sync_engine, fam)
    assert '<a href="/mailbox">2 new messages</a>' in (await admin_client.get("/")).text


async def test_a_deleting_account_is_labelled(admin_client, sync_engine):
    make_admin(sync_engine)
    fam = _family(sync_engine, "leaving@example.com", deleted_at=NOW - timedelta(days=1))
    _message(sync_engine, fam)
    await admin_sign_in(admin_client)

    r = await admin_client.get("/mailbox")

    assert "leaving@example.com" in r.text
    assert "(account being deleted)" in r.text


async def test_the_menu_links_the_mailbox(admin_client, sync_engine):
    make_admin(sync_engine)
    await admin_sign_in(admin_client)
    assert '<a href="/mailbox">Mailbox</a>' in (await admin_client.get("/")).text
    with Session(sync_engine) as db:
        assert db.scalars(select(User)).first() is not None


def test_no_admin_template_uses_an_inline_style():
    """The admin CSP (default-src 'self') makes browsers ignore style="…", so a template
    that relies on one renders wrong while every test passes (row 111 review)."""
    from pathlib import Path

    templates = Path(__file__).resolve().parents[2] / "app" / "admin" / "templates"
    offenders = [p.name for p in templates.glob("*.html") if 'style="' in p.read_text()]
    assert offenders == []


async def test_message_line_breaks_are_kept(admin_client, sync_engine):
    make_admin(sync_engine)
    fam = _family(sync_engine, "lines@example.com")
    _message(sync_engine, fam, body="First line\n\nSecond paragraph")
    await admin_sign_in(admin_client)

    r = await admin_client.get("/mailbox")

    assert '<p class="message-body">First line\n\nSecond paragraph</p>' in r.text
    css = (await admin_client.get("/static/admin.css")).text
    assert ".message-body" in css
    assert "white-space: pre-wrap" in css


# --- Row 123: who wrote, and their account ---

IPHONE = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_5 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/18.5 Mobile/15E148 Safari/604.1"
)
SENDER = {"sender_ip": "203.0.113.7", "sender_country": "US", "sender_browser": IPHONE}


def _diary(sync_engine, owner, name="Trips") -> uuid.UUID:
    with Session(sync_engine) as db:
        d = Diary(id=uuid.uuid4(), owner_user_id=owner, name=name, slug="d", timezone="UTC")
        db.add(d)
        db.commit()
        return d.id


async def _mailbox(admin_client) -> tuple[str, str]:
    """The page's open and done parts."""
    await admin_sign_in(admin_client)
    r = await admin_client.get("/mailbox")
    assert r.status_code == 200, r.text
    open_part, done_part = r.text.split("<h2>Done</h2>")
    return open_part, done_part


async def test_open_message_shows_sender_and_account(admin_client, sync_engine):
    make_admin(sync_engine)
    fam = _family(
        sync_engine, "sam@example.com", display_name="Sam Example", subscription_tier="plus"
    )
    _message(sync_engine, fam, body="My events stopped", **SENDER)
    trips = _diary(sync_engine, fam)
    with Session(sync_engine) as db:
        db.add(
            OAuthToken(
                id=uuid.uuid4(),
                user_id=fam,
                provider="google",
                access_token_ciphertext=b"x",
                scopes_granted=["calendar.readonly"],
                revoked_at=datetime(2026, 12, 17, tzinfo=UTC),
            )  # fmt: skip
        )
        db.add(
            ScanRun(
                id=uuid.uuid4(),
                diary_id=trips,
                triggered_by="beat",
                started_at=NOW,
                status="failed",
                errors=[{"source": "rules", "message": "Could not check"}],
            )  # fmt: skip
        )
        db.commit()

    html, _ = await _mailbox(admin_client)

    for text in (
        "Sam Example", "sam@example.com", "Plus", "Safari on iPhone · US · ", "203.0.113.7", IPHONE,
        "Account now", "disconnected since 2026-12-17", "Trips", "failed", "Could not check",
    ):  # fmt: skip
        assert text in html, text


async def test_done_message_shows_no_account_details(admin_client, sync_engine):
    make_admin(sync_engine)
    fam = _family(sync_engine, "old@example.com", display_name="Sam Example")
    _message(sync_engine, fam, done_at=NOW, **SENDER)

    _, done_part = await _mailbox(admin_client)

    assert "Sam Example" in done_part
    assert "203.0.113.7" in done_part
    assert "Account now" not in done_part


async def test_a_message_from_before_reads_clearly(admin_client, sync_engine):
    make_admin(sync_engine)
    fam = _family(sync_engine, "before@example.com")
    _message(sync_engine, fam)

    html, _ = await _mailbox(admin_client)

    for text in (
        "no name", "IP not recorded", "country not recorded", "browser not recorded",
        "Google Calendar: not connected", "No diaries",
    ):  # fmt: skip
        assert text in html, text
    # Disconnecting deletes the connection, so "never" would be a guess.
    assert "never connected" not in html
    assert "None" not in html


async def test_browser_name_and_diary_names_are_escaped(admin_client, sync_engine):
    make_admin(sync_engine)
    bad = "<script>x</script>"
    fam = _family(sync_engine, "bad@example.com", display_name=bad)
    _message(sync_engine, fam, sender_browser=bad)
    _diary(sync_engine, fam, name=bad)

    html, _ = await _mailbox(admin_client)

    assert "<script>x" not in html
    assert html.count("&lt;script&gt;x&lt;/script&gt;") == 3  # each one is shown, escaped


# --- Row 123: deleting a message ---


def _exists(sync_engine, message_id) -> bool:
    with Session(sync_engine) as db:
        return db.get(DeveloperMessage, message_id) is not None


def _deletes(sync_engine) -> list[AuditLog]:
    with Session(sync_engine) as db:
        q = select(AuditLog).where(AuditLog.action == "admin.message.delete")
        return list(db.scalars(q))


async def test_delete_asks_first(admin_client, sync_engine):
    make_admin(sync_engine)
    fam = _family(sync_engine, "ask@example.com", display_name="Sam Example")
    mid = _message(sync_engine, fam, body="Delete this one", **SENDER)
    html, _ = await _mailbox(admin_client)
    assert f'href="/mailbox/{mid}/delete"' in html

    r = await admin_client.get(f"/mailbox/{mid}/delete")

    assert r.status_code == 200
    for text in ("Delete this one", "Sam Example", "203.0.113.7", "This can't be undone."):
        assert text in r.text, text
    assert _exists(sync_engine, mid)


@pytest.mark.parametrize("done", [False, True])
async def test_delete_removes_the_message(admin_client, sync_engine, done):
    make_admin(sync_engine)
    fam = _family(sync_engine, "gone@example.com")
    mid = _message(sync_engine, fam, body="Secret text", done_at=NOW if done else None)
    other = _message(sync_engine, fam, body="Keep this")
    csrf = await admin_sign_in(admin_client)
    assert f'href="/mailbox/{mid}/delete"' in (await admin_client.get("/mailbox")).text

    r = await admin_client.post(f"/mailbox/{mid}/delete", data={"csrf": csrf})

    assert r.status_code == 303
    assert r.headers["location"] == "/mailbox"
    assert not _exists(sync_engine, mid)
    assert _exists(sync_engine, other)
    [entry] = _deletes(sync_engine)
    assert entry.target_id == mid
    assert entry.meta is None


async def test_delete_lowers_the_home_count(admin_client, sync_engine):
    from app.admin.mailbox import open_message_count

    make_admin(sync_engine)
    fam = _family(sync_engine, "fewer@example.com")
    mid = _message(sync_engine, fam)
    _message(sync_engine, fam)
    csrf = await admin_sign_in(admin_client)
    with Session(sync_engine) as db:
        assert open_message_count(db) == 2

    await admin_client.post(f"/mailbox/{mid}/delete", data={"csrf": csrf})

    with Session(sync_engine) as db:
        assert open_message_count(db) == 1


async def test_delete_twice_is_harmless(admin_client, sync_engine):
    make_admin(sync_engine)
    fam = _family(sync_engine, "again@example.com")
    mid = _message(sync_engine, fam)
    csrf = await admin_sign_in(admin_client)

    await admin_client.post(f"/mailbox/{mid}/delete", data={"csrf": csrf})
    second = await admin_client.post(f"/mailbox/{mid}/delete", data={"csrf": csrf})
    confirm = await admin_client.get(f"/mailbox/{mid}/delete")

    assert (second.status_code, second.headers["location"]) == (303, "/mailbox")
    assert (confirm.status_code, confirm.headers["location"]) == (303, "/mailbox")
    assert len(_deletes(sync_engine)) == 1


async def test_delete_without_csrf_is_refused(admin_client, sync_engine):
    make_admin(sync_engine)
    fam = _family(sync_engine, "nocsrf@example.com")
    mid = _message(sync_engine, fam)
    await admin_sign_in(admin_client)

    r = await admin_client.post(f"/mailbox/{mid}/delete", data={"csrf": "wrong"})

    assert r.status_code == 403
    assert _exists(sync_engine, mid)


async def test_delete_signed_out_goes_to_sign_in(admin_client, sync_engine):
    fam = _family(sync_engine, "out@example.com")
    mid = _message(sync_engine, fam)

    r = await admin_client.post(f"/mailbox/{mid}/delete", data={"csrf": "x"})

    assert r.headers["location"].endswith("/login")
    assert _exists(sync_engine, mid)


# --- Done and its audit line are saved together; the Done list is paged ---


async def test_done_is_not_saved_when_its_audit_line_cant_be(
    admin_client, sync_engine, monkeypatch
):
    from app.admin import audit

    make_admin(sync_engine)
    fam = _family(sync_engine, "together@example.com")
    mid = _message(sync_engine, fam)
    csrf = await admin_sign_in(admin_client)

    def broken(*args, **kwargs):
        raise RuntimeError("audit log unavailable")

    monkeypatch.setattr(audit, "record", broken)
    with pytest.raises(RuntimeError, match="audit log unavailable"):
        await admin_client.post(f"/mailbox/{mid}/done", data={"csrf": csrf})

    assert _done_at(sync_engine, mid) is None


def _done_messages(sync_engine, user_id, count: int, **kw) -> None:
    """Done #1 is the newest."""
    with Session(sync_engine) as db:
        db.add_all(
            DeveloperMessage(
                id=uuid.uuid4(), user_id=user_id, callback_email="me@example.org",
                body=f"Done #{i}.", created_at=NOW - timedelta(days=1),
                done_at=kw.get("done_at", NOW - timedelta(minutes=i)),
            )
            for i in range(1, count + 1)
        )  # fmt: skip
        db.commit()


def _shown(html: str) -> list[int]:
    return [int(n) for n in re.findall(r"Done #(\d+)\.", html)]


async def test_the_done_list_is_paged_newest_first(admin_client, sync_engine):
    make_admin(sync_engine)
    fam = _family(sync_engine, "many@example.com")
    _done_messages(sync_engine, fam, 45)
    _message(sync_engine, fam, body="Still open")
    await admin_sign_in(admin_client)

    first = (await admin_client.get("/mailbox")).text
    assert _shown(first) == list(range(1, 21))
    assert '<a href="/mailbox?page=2#done">Older</a>' in first
    assert ">Newer</a>" not in first

    second = (await admin_client.get("/mailbox?page=2")).text
    assert _shown(second) == list(range(21, 41))
    assert '<a href="/mailbox?page=1#done">Newer</a>' in second
    assert '<a href="/mailbox?page=3#done">Older</a>' in second
    assert "Still open" in second  # every page still shows what's waiting

    last = (await admin_client.get("/mailbox?page=3")).text
    assert _shown(last) == list(range(41, 46))
    assert ">Older</a>" not in last


async def test_messages_done_at_the_same_moment_are_each_shown_once(admin_client, sync_engine):
    make_admin(sync_engine)
    fam = _family(sync_engine, "same@example.com")
    _done_messages(sync_engine, fam, 30, done_at=NOW)
    await admin_sign_in(admin_client)

    pages = [(await admin_client.get(f"/mailbox?page={n}")).text for n in (1, 2)]

    assert sorted(n for html in pages for n in _shown(html)) == list(range(1, 31))


async def test_a_short_done_list_has_no_page_links(admin_client, sync_engine):
    make_admin(sync_engine)
    fam = _family(sync_engine, "few@example.com")
    _done_messages(sync_engine, fam, 20)
    await admin_sign_in(admin_client)

    html = (await admin_client.get("/mailbox")).text

    assert _shown(html) == list(range(1, 21))
    assert ">Older</a>" not in html
    assert ">Newer</a>" not in html


@pytest.mark.parametrize(
    ("page", "first_shown"),
    [("0", 1), ("-4", 1), ("abc", 1), ("", 1), ("99", 21), ("9" * 30, 21), ("9" * 5000, 1)],
)
async def test_a_page_that_isnt_there_shows_the_nearest(
    admin_client, sync_engine, page, first_shown
):
    make_admin(sync_engine)
    fam = _family(sync_engine, "odd@example.com")
    _done_messages(sync_engine, fam, 25)
    await admin_sign_in(admin_client)

    r = await admin_client.get("/mailbox", params={"page": page})

    assert r.status_code == 200
    assert _shown(r.text)[0] == first_shown
