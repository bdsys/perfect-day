"""Admin panel sign-in: admins only, server sessions, CSRF, lockout, asking again (row 62)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.models import AuditLog, User
from tests.integration.admin_helpers import (
    ADMIN_PASSWORD,
    admin_sign_in,
    csrf_from,
    make_admin,
    post_login,
)

WRONG = "Wrong email or password."


async def test_admin_signs_in_and_sees_home(admin_client, sync_engine):
    make_admin(sync_engine)
    r = await post_login(admin_client, "op@example.com", ADMIN_PASSWORD)
    assert r.status_code == 303
    assert r.headers["location"] == "/"
    cookie = next(v for k, v in r.headers.multi_items() if k == "set-cookie" and "pd_admin=" in v)
    low = cookie.lower()
    assert "httponly" in low
    assert "samesite=strict" in low
    assert "secure" not in low
    assert "max-age" not in low
    with Session(sync_engine) as db:
        row = db.query(AuditLog).filter(AuditLog.action == "admin.session.sign_in").one()
        assert row.meta is None
    assert (await admin_client.get("/")).status_code == 200


async def test_non_admin_with_right_password_refused(admin_client, sync_engine):
    make_admin(sync_engine, email="mum@example.com", is_admin=False)
    r = await post_login(admin_client, "mum@example.com", ADMIN_PASSWORD)
    assert WRONG in r.text
    assert "pd_admin=" not in r.headers.get("set-cookie", "")


async def test_wrong_password_refused(admin_client, sync_engine):
    make_admin(sync_engine)
    r = await post_login(admin_client, "op@example.com", "nope nope nope")
    assert WRONG in r.text
    r = await post_login(admin_client, "nobody@example.com", "nope nope nope")
    assert WRONG in r.text


async def test_pending_deletion_admin_refused(admin_client, sync_engine):
    now = datetime.now(UTC)
    make_admin(sync_engine, deleted_at=now, hard_delete_after=now + timedelta(days=5))
    r = await post_login(admin_client, "op@example.com", ADMIN_PASSWORD)
    assert WRONG in r.text


async def test_five_failures_lock_the_address(admin_client, sync_engine):
    from app.admin.sessions import get_redis_sync

    make_admin(sync_engine)
    for _ in range(5):
        await post_login(admin_client, "op@example.com", "wrong password!")
    r = await post_login(admin_client, "op@example.com", ADMIN_PASSWORD)
    assert "Too many tries. Try again in 15 minutes." in r.text
    assert "pd_admin=" not in r.headers.get("set-cookie", "")
    ttl = get_redis_sync().ttl("admin:login_fail:192.168.50.7")
    assert 1 <= ttl <= 900


async def test_login_without_csrf_refused(admin_client, sync_engine):
    make_admin(sync_engine)
    await admin_client.get("/login")
    r = await admin_client.post(
        "/login", data={"email": "op@example.com", "password": ADMIN_PASSWORD, "csrf": "x"}
    )
    assert r.status_code == 403


async def test_home_requires_sign_in(admin_client):
    r = await admin_client.get("/")
    assert r.status_code == 303
    assert r.headers["location"] == "/login"


def test_session_ends_after_idle(redis_container):
    from app.admin import sessions

    r = _redis(redis_container)
    now = datetime.now(UTC)
    token, _ = sessions.create_session(r, _uid(), now - timedelta(minutes=31))
    assert sessions.load_session(r, token, now) is None


def test_session_ends_after_8_hours_even_when_active(redis_container):
    from app.admin import sessions

    r = _redis(redis_container)
    now = datetime.now(UTC)
    start = now - timedelta(hours=8, minutes=1)
    token, _ = sessions.create_session(r, _uid(), start)
    # Active all along: every 20 minutes.
    t = start
    while t < now - timedelta(minutes=1):
        t += timedelta(minutes=20)
        if t >= now:
            break
        if sessions.load_session(r, token, t) is None:
            break
    assert sessions.load_session(r, token, now) is None


def test_session_survives_inside_limits(redis_container):
    from app.admin import sessions

    r = _redis(redis_container)
    now = datetime.now(UTC)
    token, s = sessions.create_session(r, _uid(), now - timedelta(minutes=10))
    loaded = sessions.load_session(r, token, now)
    assert loaded is not None
    assert loaded.user_id == s.user_id
    assert not sessions.needs_reauth(loaded, now)
    assert sessions.needs_reauth(loaded, now + timedelta(minutes=6))


async def test_logout_kills_session(admin_client, sync_engine):
    make_admin(sync_engine)
    csrf = await admin_sign_in(admin_client)
    cookie = admin_client.cookies.get("pd_admin")
    r = await admin_client.post("/logout", data={"csrf": csrf})
    assert r.status_code == 303
    admin_client.cookies.set("pd_admin", cookie)
    r = await admin_client.get("/")
    assert r.status_code == 303
    assert r.headers["location"] == "/login"


async def test_logout_needs_csrf(admin_client, sync_engine):
    make_admin(sync_engine)
    await admin_sign_in(admin_client)
    r = await admin_client.post("/logout", data={"csrf": "wrong"})
    assert r.status_code == 403
    assert (await admin_client.get("/")).status_code == 200


async def test_admin_flag_removed_ends_access(admin_client, sync_engine):
    make_admin(sync_engine)
    await admin_sign_in(admin_client)
    with sync_engine.begin() as conn:
        conn.execute(sa.update(User).values(is_admin=False))
    r = await admin_client.get("/")
    assert r.status_code == 303


async def test_reauth_accepts_password_and_keeps_only_local_next(admin_client, sync_engine):
    make_admin(sync_engine)
    await admin_sign_in(admin_client)
    page = await admin_client.get("/reauth", params={"next": "//evil.example"})
    assert page.status_code == 200
    r = await admin_client.post(
        "/reauth",
        data={"password": ADMIN_PASSWORD, "csrf": csrf_from(page.text), "next": "//evil.example"},
    )
    assert r.status_code == 303
    assert r.headers["location"] == "/"
    r = await admin_client.post(
        "/reauth",
        data={"password": ADMIN_PASSWORD, "csrf": csrf_from(page.text), "next": "/users"},
    )
    assert r.headers["location"] == "/users"


async def test_reauth_wrong_password(admin_client, sync_engine):
    make_admin(sync_engine)
    await admin_sign_in(admin_client)
    page = await admin_client.get("/reauth", params={"next": "/users"})
    r = await admin_client.post(
        "/reauth", data={"password": "nope nope nope", "csrf": csrf_from(page.text), "next": "/"}
    )
    assert WRONG in r.text


def test_audit_refuses_email_in_meta(sync_engine):
    import pytest

    from app.admin import audit

    uid = make_admin(sync_engine)
    with Session(sync_engine) as db, pytest.raises(ValueError):
        audit.record(db, uid, "admin.user.create", meta={"who": "mum@example.com"})


def _uid():
    import uuid

    return uuid.uuid4()


def _redis(redis_container):
    import redis

    return redis.Redis.from_url(
        f"redis://{redis_container.get_container_host_ip()}"
        f":{redis_container.get_exposed_port(6379)}/0"
    )


async def test_stylesheet_is_served_and_linked(admin_client):
    """Review, Minor 1: the CSP blocks inline styles, so the pages link a file."""
    page = await admin_client.get("/login")
    assert '<link rel="stylesheet" href="/static/admin.css">' in page.text
    css = await admin_client.get("/static/admin.css")
    assert css.status_code == 200
    assert css.headers["content-type"].startswith("text/css")
    assert ".problem" in css.text
