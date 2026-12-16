"""The admin Mailbox for families' messages (tracker row 111)."""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AuditLog, DeveloperMessage, User
from tests.integration.admin_helpers import admin_sign_in, make_admin

NOW = datetime.now(UTC)


def _family(sync_engine, email: str, **kw) -> uuid.UUID:
    return make_admin(sync_engine, email=email, is_admin=False, **kw)


def _message(sync_engine, user_id, body="Hello", email="me@example.org", ago=timedelta(0)):
    with Session(sync_engine) as db:
        m = DeveloperMessage(
            id=uuid.uuid4(), user_id=user_id, callback_email=email, body=body,
            created_at=NOW - ago,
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
