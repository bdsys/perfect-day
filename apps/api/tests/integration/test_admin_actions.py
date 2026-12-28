"""Admin panel actions: users, diaries and entries, as admin.sh does them (tracker row 62)."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, date, datetime, timedelta
from unittest.mock import AsyncMock, patch

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AuditLog, Diary, Entry, EntryPhoto, OAuthToken, Photo, ScanJob, User
from tests.integration.admin_helpers import ADMIN_PASSWORD, admin_sign_in, csrf_from, make_admin

XSS = "<script>alert(1)</script>"


def _user(sync_engine, email: str, **kw) -> uuid.UUID:
    with Session(sync_engine) as db:
        u = User(id=uuid.uuid4(), email=email, **kw)
        db.add(u)
        db.commit()
        return u.id


def _diary(sync_engine, user_id: uuid.UUID, name: str = "Family") -> uuid.UUID:
    with Session(sync_engine) as db:
        d = Diary(id=uuid.uuid4(), owner_user_id=user_id, name=name,
                  slug=f"d-{uuid.uuid4().hex[:6]}", timezone="UTC")
        db.add(d)
        db.flush()
        db.add(ScanJob(diary_id=d.id))
        db.commit()
        return d.id


def _entry(sync_engine, diary_id: uuid.UUID, title: str = "Park day") -> uuid.UUID:
    with Session(sync_engine) as db:
        e = Entry(id=uuid.uuid4(), diary_id=diary_id, entry_date=date(2026, 11, 20),
                  title=title, status="draft", created_by="manual", body_source="fallback")
        db.add(e)
        db.commit()
        return e.id


def _store_photo(sync_engine, s3, bucket: str, user_id: uuid.UUID, entry_id=None) -> None:
    from app.core.photo_crypto import generate_dek, wrap_dek

    with Session(sync_engine) as db:
        pid = uuid.uuid4()
        photo = Photo(id=pid, user_id=user_id, s3_key=f"{user_id}/{pid}.enc",
                      thumbnail_s3_key=f"{user_id}/{pid}_thumb.enc", mime_type="image/jpeg",
                      bytes=1, finalized_at=datetime.now(tz=UTC),
                      dek_ciphertext=wrap_dek(generate_dek(), user_id), source="upload")
        db.add(photo)
        db.flush()
        if entry_id:
            db.add(EntryPhoto(entry_id=entry_id, photo_id=pid))
        db.commit()
        for key in (photo.s3_key, photo.thumbnail_s3_key):
            s3.put_object(Bucket=bucket, Key=key, Body=b"x")


def _keys(s3, bucket: str, prefix: str) -> list[str]:
    return [o["Key"] for o in s3.list_objects_v2(Bucket=bucket, Prefix=prefix).get("Contents", [])]


def _audit(sync_engine, action: str) -> list[AuditLog]:
    with Session(sync_engine) as db:
        return list(db.scalars(select(AuditLog).where(AuditLog.action == action)))


def _age_reauth(admin_client, minutes: int) -> None:
    from app.admin import sessions

    token = admin_client.cookies.get("pd_admin")
    r = sessions.get_redis_sync()
    s = sessions.load_session(r, token, datetime.now(UTC))
    assert s is not None
    s.reauth_at = datetime.now(UTC) - timedelta(minutes=minutes)
    sessions._save(r, s)


async def test_session_written_straight_into_redis_is_refused(admin_client, sync_engine):
    """Review, Important 2: anything that can write to Redis (the web container can reach
    it) must not be able to mint an admin session."""
    from app.admin.sessions import get_redis_sync

    admin = make_admin(sync_engine)
    token = "forged-token-0123456789"  # noqa: S105  # a forged cookie, not a secret
    now = datetime.now(UTC).isoformat()
    forged = {"user_id": str(admin), "csrf": "c", "created_at": now, "last_seen": now,
              "reauth_at": now}
    key = f"admin:session:{hashlib.sha256(token.encode()).hexdigest()}"
    get_redis_sync().set(key, json.dumps(forged), ex=1800)
    admin_client.cookies.set("pd_admin", token)
    r = await admin_client.get("/")
    assert r.status_code == 303
    assert r.headers["location"] == "/login"


async def test_tampered_session_is_refused(admin_client, sync_engine):
    from app.admin.sessions import get_redis_sync

    make_admin(sync_engine)
    other = _user(sync_engine, "other-admin@example.com", is_admin=True)
    await admin_sign_in(admin_client)
    token = admin_client.cookies.get("pd_admin")
    key = f"admin:session:{hashlib.sha256(token.encode()).hexdigest()}"
    r = get_redis_sync()
    raw = r.get(key).decode()
    assert str(other) not in raw
    data = json.loads(raw)
    inner = json.loads(data["v"]) if "v" in data else data
    inner["user_id"] = str(other)
    if "v" in data:
        data["v"] = json.dumps(inner)
    else:
        data = inner
    r.set(key, json.dumps(data), ex=1800)
    resp = await admin_client.get("/")
    assert resp.status_code == 303
    assert resp.headers["location"] == "/login"


# Hard deletes run the app's own code ------------------------------------------


async def test_user_hard_delete_removes_photos_from_storage(
    admin_client, sync_engine, s3_client, photos_bucket
):
    from app.core.security import encrypt_oauth_token

    make_admin(sync_engine)
    uid = _user(sync_engine, "gone@example.com", avatar_s3_key=None)
    did = _diary(sync_engine, uid)
    eid = _entry(sync_engine, did)
    _store_photo(sync_engine, s3_client, photos_bucket, uid, eid)
    _store_photo(sync_engine, s3_client, photos_bucket, uid)
    s3_client.put_object(Bucket=photos_bucket, Key=f"{uid}/avatar/a.enc", Body=b"x")
    with Session(sync_engine) as db:
        db.add(OAuthToken(user_id=uid, provider="google",
                          access_token_ciphertext=encrypt_oauth_token("access-1"),
                          refresh_token_ciphertext=encrypt_oauth_token("refresh-1"),
                          scopes_granted=["calendar.readonly"]))
        db.commit()
    assert len(_keys(s3_client, photos_bucket, f"{uid}/")) == 5

    csrf = await admin_sign_in(admin_client)
    page = await admin_client.get(f"/users/{uid}/delete")
    assert page.status_code == 200
    assert "1 diary" in page.text or "Diaries: 1" in page.text or ">1<" in page.text
    revoke = AsyncMock()
    with patch("app.services.google_revoke.revoke_google_secret", revoke):
        r = await admin_client.post(
            f"/users/{uid}/delete",
            data={"csrf": csrf, "mode": "hard", "confirm": "GONE@example.com"},
        )
    assert r.status_code in (200, 303), r.text
    with Session(sync_engine) as db:
        assert db.get(User, uid) is None
    assert _keys(s3_client, photos_bucket, f"{uid}/") == []
    assert [c.args[0] for c in revoke.await_args_list] == ["refresh-1"]
    rows = _audit(sync_engine, "admin.user.hard_delete")
    assert len(rows) == 1
    assert rows[0].target_id == uid
    assert "@" not in json.dumps(rows[0].meta or {})


async def test_hard_delete_wrong_confirm_refused(admin_client, sync_engine):
    make_admin(sync_engine)
    uid = _user(sync_engine, "stay@example.com")
    csrf = await admin_sign_in(admin_client)
    r = await admin_client.post(
        f"/users/{uid}/delete", data={"csrf": csrf, "mode": "hard", "confirm": "nope"}
    )
    assert r.status_code == 400
    with Session(sync_engine) as db:
        u = db.get(User, uid)
        assert u is not None
        assert u.deleted_at is None


async def test_delete_needs_fresh_password_after_15_minutes(admin_client, sync_engine):
    make_admin(sync_engine)
    uid = _user(sync_engine, "fresh@example.com")
    csrf = await admin_sign_in(admin_client)
    _age_reauth(admin_client, 16)
    r = await admin_client.post(
        f"/users/{uid}/delete", data={"csrf": csrf, "mode": "soft", "confirm": ""}
    )
    assert r.status_code == 303
    assert r.headers["location"] == f"/reauth?next=/users/{uid}/delete"
    with Session(sync_engine) as db:
        assert db.get(User, uid).deleted_at is None
    # After typing the password again, the same form works.
    page = await admin_client.get("/reauth", params={"next": f"/users/{uid}/delete"})
    await admin_client.post("/reauth", data={"password": ADMIN_PASSWORD,
                                             "csrf": csrf_from(page.text), "next": "/"})
    r = await admin_client.post(
        f"/users/{uid}/delete", data={"csrf": csrf, "mode": "soft", "confirm": ""}
    )
    with Session(sync_engine) as db:
        assert db.get(User, uid).deleted_at is not None


async def test_plan_change_needs_fresh_password(admin_client, sync_engine):
    make_admin(sync_engine)
    uid = _user(sync_engine, "plan@example.com")
    csrf = await admin_sign_in(admin_client)
    _age_reauth(admin_client, 16)
    r = await admin_client.post(f"/users/{uid}/plan", data={"csrf": csrf, "tier": "plus"})
    assert r.status_code == 303
    assert r.headers["location"].startswith("/reauth?next=")
    with Session(sync_engine) as db:
        assert db.get(User, uid).subscription_tier == "free"


async def test_plan_change_audited_without_email(admin_client, sync_engine):
    make_admin(sync_engine)
    uid = _user(sync_engine, "plan2@example.com")
    csrf = await admin_sign_in(admin_client)
    r = await admin_client.post(f"/users/{uid}/plan", data={"csrf": csrf, "tier": "family"})
    assert r.status_code == 303
    with Session(sync_engine) as db:
        assert db.get(User, uid).subscription_tier == "family"
    rows = _audit(sync_engine, "admin.user.set_tier")
    assert [r.meta for r in rows] == [{"from": "free", "to": "family"}]


async def test_plan_change_refuses_unknown_tier(admin_client, sync_engine):
    make_admin(sync_engine)
    uid = _user(sync_engine, "plan3@example.com")
    csrf = await admin_sign_in(admin_client)
    r = await admin_client.post(f"/users/{uid}/plan", data={"csrf": csrf, "tier": "tier1"})
    assert r.status_code == 400
    with Session(sync_engine) as db:
        assert db.get(User, uid).subscription_tier == "free"


async def test_delete_twice_shows_not_found(admin_client, sync_engine):
    make_admin(sync_engine)
    uid = _user(sync_engine, "twice@example.com")
    csrf = await admin_sign_in(admin_client)
    data = {"csrf": csrf, "mode": "hard", "confirm": "twice@example.com"}
    first = await admin_client.post(f"/users/{uid}/delete", data=data)
    assert first.status_code in (200, 303)
    second = await admin_client.post(f"/users/{uid}/delete", data=data)
    assert second.status_code == 404
    assert (await admin_client.get(f"/users/{uuid.uuid4()}/delete")).status_code == 404
    assert (await admin_client.get("/users/not-a-uuid/delete")).status_code == 404


async def test_soft_delete_user_cascades(admin_client, sync_engine):
    make_admin(sync_engine)
    uid = _user(sync_engine, "soft@example.com")
    did = _diary(sync_engine, uid)
    _entry(sync_engine, did)
    csrf = await admin_sign_in(admin_client)
    r = await admin_client.post(
        f"/users/{uid}/delete", data={"csrf": csrf, "mode": "soft", "confirm": ""}
    )
    assert r.status_code == 303
    with Session(sync_engine) as db:
        assert db.get(User, uid).deleted_at is not None
        assert db.get(Diary, did).deleted_at is not None
        assert all(e.deleted_at is not None for e in db.scalars(select(Entry)))
        erased_on = f"{db.get(User, uid).hard_delete_after:%Y-%m-%d}"
    assert len(_audit(sync_engine, "admin.user.soft_delete")) == 1

    # Row 142: the panel shows the date, and a second try changes nothing.
    assert erased_on in (await admin_client.get("/users")).text
    page = (await admin_client.get(f"/users/{uid}/delete")).text
    assert f"Erased on {erased_on}." in page and 'value="soft"' not in page
    again = await admin_client.post(f"/users/{uid}/delete", data={"csrf": csrf, "mode": "soft"})
    assert again.status_code == 409 and f"It is erased on {erased_on}." in again.text
    assert len(_audit(sync_engine, "admin.user.soft_delete")) == 1


async def test_diary_hard_delete_confirm_is_name(admin_client, sync_engine):
    make_admin(sync_engine)
    uid = _user(sync_engine, "downer@example.com")
    did = _diary(sync_engine, uid, name="Summer 2026")
    csrf = await admin_sign_in(admin_client)
    page = await admin_client.get(f"/diaries/{did}/delete")
    assert "Summer 2026" in page.text
    bad = await admin_client.post(
        f"/diaries/{did}/delete", data={"csrf": csrf, "mode": "hard", "confirm": "summer 2026"}
    )
    assert bad.status_code == 400
    ok = await admin_client.post(
        f"/diaries/{did}/delete", data={"csrf": csrf, "mode": "hard", "confirm": "Summer 2026"}
    )
    assert ok.status_code in (200, 303)
    with Session(sync_engine) as db:
        assert db.get(Diary, did) is None
    assert len(_audit(sync_engine, "admin.diary.hard_delete")) == 1


async def test_entry_hard_delete_confirm_is_date(admin_client, sync_engine):
    make_admin(sync_engine)
    uid = _user(sync_engine, "eowner@example.com")
    did = _diary(sync_engine, uid)
    eid = _entry(sync_engine, did)
    csrf = await admin_sign_in(admin_client)
    bad = await admin_client.post(
        f"/entries/{eid}/delete", data={"csrf": csrf, "mode": "hard", "confirm": "yes"}
    )
    assert bad.status_code == 400
    ok = await admin_client.post(
        f"/entries/{eid}/delete", data={"csrf": csrf, "mode": "hard", "confirm": "2026-11-20"}
    )
    assert ok.status_code == 303
    with Session(sync_engine) as db:
        assert db.get(Entry, eid) is None
    assert len(_audit(sync_engine, "admin.entry.hard_delete")) == 1


# Lists, creating, escaping ------------------------------------------------------


async def test_entry_list_escapes_html_title(admin_client, sync_engine):
    make_admin(sync_engine)
    uid = _user(sync_engine, "x@example.com")
    did = _diary(sync_engine, uid)
    _entry(sync_engine, did, title=XSS)
    await admin_sign_in(admin_client)
    r = await admin_client.get(f"/diaries/{did}/entries")
    assert r.status_code == 200
    assert XSS not in r.text
    assert "&lt;script&gt;" in r.text


async def test_diary_list_escapes_html_name(admin_client, sync_engine):
    make_admin(sync_engine)
    uid = _user(sync_engine, "y@example.com")
    did = _diary(sync_engine, uid, name=XSS)
    await admin_sign_in(admin_client)
    for path in (f"/users/{uid}/diaries", f"/diaries/{did}/delete"):
        r = await admin_client.get(path)
        assert r.status_code == 200
        assert XSS not in r.text
        assert "&lt;script&gt;" in r.text


async def test_users_list_shows_emails_and_plans(admin_client, sync_engine):
    make_admin(sync_engine)
    _user(sync_engine, "listed@example.com", subscription_tier="plus")
    await admin_sign_in(admin_client)
    r = await admin_client.get("/users")
    assert "listed@example.com" in r.text
    assert "plus" in r.text


async def test_create_user_form_has_no_admin_option(admin_client, sync_engine):
    make_admin(sync_engine)
    csrf = await admin_sign_in(admin_client)
    form = await admin_client.get("/users/new")
    assert 'name="is_admin"' not in form.text
    assert 'name="admin"' not in form.text
    r = await admin_client.post(
        "/users/new",
        data={"csrf": csrf, "email": "new@example.com", "password": "Password1!",
              "tier": "free", "is_admin": "true", "admin": "true"},
    )
    assert r.status_code == 303
    with Session(sync_engine) as db:
        u = db.scalars(select(User).where(User.email == "new@example.com")).one()
        assert u.is_admin is False
    assert len(_audit(sync_engine, "admin.user.create")) == 1


async def test_create_user_short_password_refused(admin_client, sync_engine):
    make_admin(sync_engine)
    csrf = await admin_sign_in(admin_client)
    r = await admin_client.post(
        "/users/new",
        data={"csrf": csrf, "email": "new2@example.com", "password": "short", "tier": "free"},
    )
    assert r.status_code == 400
    with Session(sync_engine) as db:
        assert db.scalars(select(User).where(User.email == "new2@example.com")).first() is None


async def test_create_diary_and_entry(admin_client, sync_engine):
    make_admin(sync_engine)
    uid = _user(sync_engine, "maker@example.com")
    csrf = await admin_sign_in(admin_client)
    r = await admin_client.post(
        f"/users/{uid}/diaries/new", data={"csrf": csrf, "name": "Trips", "timezone": "UTC"}
    )
    assert r.status_code == 303
    with Session(sync_engine) as db:
        d = db.scalars(select(Diary).where(Diary.owner_user_id == uid)).one()
        assert db.scalars(select(ScanJob).where(ScanJob.diary_id == d.id)).first() is not None
        did = d.id
    r = await admin_client.post(
        f"/diaries/{did}/entries/new",
        data={"csrf": csrf, "entry_date": "2026-12-01", "title": "Zoo", "body": ""},
    )
    assert r.status_code == 303
    with Session(sync_engine) as db:
        e = db.scalars(select(Entry).where(Entry.diary_id == did)).one()
        assert e.status == "draft"
        assert e.title == "Zoo"
    bad = await admin_client.post(
        f"/diaries/{did}/entries/new",
        data={"csrf": csrf, "entry_date": "not a date", "title": "", "body": ""},
    )
    assert bad.status_code == 400


async def test_purge_smoke_from_panel(admin_client, sync_engine):
    make_admin(sync_engine)
    _user(sync_engine, "smoke+1700000000@example.com")
    _user(sync_engine, "real@example.com")
    csrf = await admin_sign_in(admin_client)
    r = await admin_client.post("/users/purge-smoke", data={"csrf": csrf})
    assert r.status_code in (200, 303)
    with Session(sync_engine) as db:
        emails = set(db.scalars(select(User.email)))
    assert "smoke+1700000000@example.com" not in emails
    assert "real@example.com" in emails
    assert [r.meta for r in _audit(sync_engine, "admin.users.purge_smoke")] == [{"deleted": 1}]


async def test_post_without_csrf_refused(admin_client, sync_engine):
    make_admin(sync_engine)
    uid = _user(sync_engine, "keep@example.com")
    await admin_sign_in(admin_client)
    r = await admin_client.post(
        f"/users/{uid}/delete", data={"csrf": "wrong", "mode": "soft", "confirm": ""}
    )
    assert r.status_code == 403
    r = await admin_client.post(f"/users/{uid}/plan", data={"tier": "plus"})
    assert r.status_code == 403
    with Session(sync_engine) as db:
        u = db.get(User, uid)
        assert u.deleted_at is None
        assert u.subscription_tier == "free"


async def test_actions_need_sign_in(admin_client, sync_engine):
    uid = _user(sync_engine, "anon@example.com")
    for path in ("/users", f"/users/{uid}/delete", f"/users/{uid}/diaries"):
        r = await admin_client.get(path)
        assert r.status_code == 303
        assert r.headers["location"] == "/login"


# PR #120's deferred minors (2026-12-05) -------------------------------------------


async def test_diary_hard_delete_double_click_is_not_a_500(admin_client, sync_engine, monkeypatch):
    """The second of two fast clicks finds the diary, then the first click's delete removes
    the row before the second marks it: the second answers not-found, never a 500."""
    from app.services import admin_ops

    make_admin(sync_engine)
    uid = _user(sync_engine, "dbl@example.com")
    did = _diary(sync_engine, uid, name="Twice")
    csrf = await admin_sign_in(admin_client)
    real = admin_ops.mark_diary_for_hard_delete

    def first_click_wins(db, diary, now):
        with Session(sync_engine) as other:
            other.delete(other.get(Diary, did))
            other.commit()
        return real(db, diary, now)

    monkeypatch.setattr(admin_ops, "mark_diary_for_hard_delete", first_click_wins)
    r = await admin_client.post(
        f"/diaries/{did}/delete", data={"csrf": csrf, "mode": "hard", "confirm": "Twice"}
    )
    assert r.status_code == 404
    assert _audit(sync_engine, "admin.diary.hard_delete") == []


async def test_user_hard_delete_double_click_is_not_a_500(admin_client, sync_engine, monkeypatch):
    from app.services import admin_ops

    make_admin(sync_engine)
    uid = _user(sync_engine, "dbl-user@example.com")
    csrf = await admin_sign_in(admin_client)
    real = admin_ops.mark_user_for_hard_delete

    def first_click_wins(db, user, now):
        with Session(sync_engine) as other:
            other.delete(other.get(User, uid))
            other.commit()
        return real(db, user, now)

    monkeypatch.setattr(admin_ops, "mark_user_for_hard_delete", first_click_wins)
    r = await admin_client.post(
        f"/users/{uid}/delete",
        data={"csrf": csrf, "mode": "hard", "confirm": "dbl-user@example.com"},
    )
    assert r.status_code == 404
    assert _audit(sync_engine, "admin.user.hard_delete") == []


async def test_panel_refuses_to_delete_the_signed_in_admin(admin_client, sync_engine):
    """Deleting your own admin account from the panel locks you out (fixable only with
    admin.sh), so the panel refuses; admin accounts are removed with admin.sh."""
    me = make_admin(sync_engine)
    csrf = await admin_sign_in(admin_client)
    page = await admin_client.get(f"/users/{me}/delete")
    assert page.status_code == 200
    assert "admin.sh" in page.text
    assert 'name="confirm"' not in page.text
    for mode in ("soft", "hard"):
        r = await admin_client.post(
            f"/users/{me}/delete", data={"csrf": csrf, "mode": mode, "confirm": "op@example.com"}
        )
        assert r.status_code == 400
    with Session(sync_engine) as db:
        u = db.get(User, me)
        assert u is not None and u.deleted_at is None and u.hard_delete_after is None


async def test_panel_refuses_to_delete_another_admin(admin_client, sync_engine):
    make_admin(sync_engine)
    other = make_admin(sync_engine, email="second-admin@example.com")
    csrf = await admin_sign_in(admin_client)
    r = await admin_client.post(
        f"/users/{other}/delete",
        data={"csrf": csrf, "mode": "hard", "confirm": "second-admin@example.com"},
    )
    assert r.status_code == 400
    with Session(sync_engine) as db:
        assert db.get(User, other).deleted_at is None
    assert _audit(sync_engine, "admin.user.hard_delete") == []


async def test_entry_delete_page_escapes_html_title(admin_client, sync_engine):
    make_admin(sync_engine)
    uid = _user(sync_engine, "ed@example.com")
    did = _diary(sync_engine, uid, name=XSS)
    eid = _entry(sync_engine, did, title=XSS)
    await admin_sign_in(admin_client)
    r = await admin_client.get(f"/entries/{eid}/delete")
    assert r.status_code == 200
    assert XSS not in r.text
    assert "&lt;script&gt;" in r.text


async def test_home_overdue_line_escapes_html_diary_name(admin_client, sync_engine):
    make_admin(sync_engine)
    uid = _user(sync_engine, "od@example.com")
    did = _diary(sync_engine, uid, name=XSS)
    with Session(sync_engine) as db:
        d = db.get(Diary, did)
        d.deleted_at = d.hard_delete_after = datetime.now(UTC) - timedelta(hours=5)
        db.commit()
    await admin_sign_in(admin_client)
    r = await admin_client.get("/")
    assert r.status_code == 200
    assert "Overdue" in r.text
    assert XSS not in r.text
    assert "&lt;script&gt;" in r.text


async def test_purge_smoke_never_takes_an_admin(admin_client, sync_engine):
    """Review of PR #121: purge-smoke matched by email only; an admin account is never one
    of the deploy's smoke accounts, whatever its address."""
    make_admin(sync_engine)
    odd_admin = make_admin(sync_engine, email="smoke+123@example.com")
    smoke = _user(sync_engine, "smoke+456@example.com")
    csrf = await admin_sign_in(admin_client)
    r = await admin_client.post("/users/purge-smoke", data={"csrf": csrf})
    assert r.status_code in (200, 303)
    with Session(sync_engine) as db:
        assert db.get(User, odd_admin) is not None
        assert db.get(User, smoke) is None
