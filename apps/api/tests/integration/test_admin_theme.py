"""Row 118: the admin panel follows the account's appearance setting, with a switch."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.orm import Session

from tests.integration.admin_helpers import admin_sign_in, make_admin


def _theme(sync_engine, user_id) -> str:
    with Session(sync_engine) as db:
        row = db.execute(text("SELECT theme FROM users WHERE id = :id"), {"id": user_id})
        return row.scalar_one()


def _set_theme(sync_engine, user_id, theme: str) -> None:
    with Session(sync_engine) as db:
        db.execute(text("UPDATE users SET theme = :t WHERE id = :id"), {"t": theme, "id": user_id})
        db.commit()


async def test_dark_admin_page_has_dark_attribute(admin_client, sync_engine):
    make_admin(sync_engine, theme="dark")
    await admin_sign_in(admin_client)
    r = await admin_client.get("/")
    assert '<html lang="en" data-theme="dark">' in r.text


async def test_light_admin_page_has_light_attribute(admin_client, sync_engine):
    make_admin(sync_engine, theme="light")
    await admin_sign_in(admin_client)
    assert '<html lang="en" data-theme="light">' in (await admin_client.get("/")).text


async def test_system_admin_page_has_no_attribute(admin_client, sync_engine):
    make_admin(sync_engine)
    await admin_sign_in(admin_client)
    r = await admin_client.get("/")
    assert '<html lang="en">' in r.text
    assert "data-theme=" not in r.text


async def test_login_page_has_no_attribute(admin_client, sync_engine):
    make_admin(sync_engine, theme="dark")
    r = await admin_client.get("/login")
    assert '<html lang="en">' in r.text
    assert "data-theme=" not in r.text


async def test_switch_saves_and_returns(admin_client, sync_engine):
    uid = make_admin(sync_engine)
    csrf = await admin_sign_in(admin_client)
    r = await admin_client.post("/theme", data={"csrf": csrf, "theme": "dark", "next": "/logs"})
    assert r.status_code == 303
    assert r.headers["location"] == "/logs"
    assert _theme(sync_engine, uid) == "dark"
    assert 'data-theme="dark"' in (await admin_client.get("/logs")).text


async def test_switch_bad_value_400_and_unchanged(admin_client, sync_engine):
    uid = make_admin(sync_engine)
    csrf = await admin_sign_in(admin_client)
    r = await admin_client.post("/theme", data={"csrf": csrf, "theme": "purple", "next": "/"})
    assert r.status_code == 400
    assert _theme(sync_engine, uid) == "system"


async def test_switch_without_csrf_403(admin_client, sync_engine):
    uid = make_admin(sync_engine)
    await admin_sign_in(admin_client)
    r = await admin_client.post("/theme", data={"theme": "dark", "next": "/"})
    assert r.status_code == 403
    assert _theme(sync_engine, uid) == "system"


async def test_switch_offsite_next_goes_home(admin_client, sync_engine):
    make_admin(sync_engine)
    csrf = await admin_sign_in(admin_client)
    r = await admin_client.post(
        "/theme", data={"csrf": csrf, "theme": "light", "next": "//evil.example"}
    )
    assert r.status_code == 303
    assert r.headers["location"] == "/"


async def test_main_site_change_shows_on_next_load(admin_client, sync_engine):
    uid = make_admin(sync_engine)
    await admin_sign_in(admin_client)
    _set_theme(sync_engine, uid, "dark")
    assert 'data-theme="dark"' in (await admin_client.get("/")).text


async def test_switch_marks_current_choice(admin_client, sync_engine):
    make_admin(sync_engine, theme="light")
    await admin_sign_in(admin_client)
    page = (await admin_client.get("/")).text
    assert 'value="light" aria-pressed="true"' in page
    assert 'value="system" aria-pressed="false"' in page
    assert 'value="dark" aria-pressed="false"' in page


async def test_switch_returns_to_the_page_it_was_on(admin_client, sync_engine):
    make_admin(sync_engine)
    await admin_sign_in(admin_client)
    page = (await admin_client.get("/logs?severity=error")).text
    assert 'name="next" value="/logs?severity=error"' in page
