"""app.services.admin_ops: the admin logic admin.sh and the panel share (tracker row 62)."""

from __future__ import annotations

import asyncio
import threading
import time
import uuid
from datetime import date

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Diary, Entry, OAuthToken, Photo, User


def _user(db: Session, email: str, **kw) -> User:
    u = User(id=uuid.uuid4(), email=email, **kw)
    db.add(u)
    db.flush()
    return u


def _photo(db: Session, user: User) -> Photo:
    p = Photo(user_id=user.id, s3_key=f"users/{user.id}/photos/{uuid.uuid4()}", source="upload")
    db.add(p)
    db.flush()
    return p


def test_purge_smoke_deletes_plain_smoke_accounts_directly(sync_engine) -> None:
    from app.services import admin_ops

    with Session(sync_engine) as db:
        _user(db, "smoke+1700000000@example.com")
        _user(db, "smoke2+1700000000@example.com")
        _user(db, "real@example.com")
        db.commit()
        assert admin_ops.purge_smoke(db) == (2, [])
    with Session(sync_engine) as db:
        assert db.scalars(select(User.email)).all() == ["real@example.com"]


def test_purge_smoke_sends_smoke_account_with_photo_through_full_delete(sync_engine) -> None:
    from app.services import admin_ops

    with Session(sync_engine) as db:
        u = _user(db, "smoke+1700000001@example.com")
        _photo(db, u)
        uid = u.id
        db.commit()
        total, full = admin_ops.purge_smoke(db)
    assert (total, full) == (1, [uid])
    with Session(sync_engine) as db:
        row = db.get(User, uid)
        assert row is not None
        assert row.hard_delete_after is not None


def test_purge_smoke_full_delete_for_avatar_or_google_token(sync_engine) -> None:
    from app.services import admin_ops

    with Session(sync_engine) as db:
        a = _user(db, "smoke+1700000002@example.com", avatar_s3_key="users/x/avatar/y")
        g = _user(db, "smoke+1700000003@example.com")
        db.add(
            OAuthToken(
                user_id=g.id, provider="google", access_token_ciphertext=b"x", scopes_granted=[]
            )
        )
        ids = {a.id, g.id}
        db.commit()
        total, full = admin_ops.purge_smoke(db)
    assert total == 2
    assert set(full) == ids


def test_create_user_refuses_existing_email(sync_engine) -> None:
    from app.services import admin_ops

    with Session(sync_engine) as db:
        _user(db, "a@example.com")
        db.commit()
        with pytest.raises(admin_ops.AdminOpsError) as e:
            admin_ops.create_user(db, email="a@example.com", password="x" * 12, tier="free")
    assert str(e.value) == "User with email 'a@example.com' already exists."


def test_find_user_message(sync_engine) -> None:
    from app.services import admin_ops

    with Session(sync_engine) as db, pytest.raises(admin_ops.AdminOpsError) as e:
        admin_ops.find_user(db, "x@example.com")
    assert str(e.value) == "No user found with email 'x@example.com'."


def test_user_summary_counts_diaries_entries_photos(sync_engine) -> None:
    from app.services import admin_ops

    with Session(sync_engine) as db:
        u = _user(db, "sum@example.com")
        for n in range(2):
            d = admin_ops.create_diary(db, u, f"Diary {n}", "UTC")
            if n == 0:
                for i in range(3):
                    admin_ops.create_entry(db, d, date(2026, 1, i + 1), f"E{i}", None)
        _photo(db, u)
        db.commit()
        assert admin_ops.user_summary(db, u) == admin_ops.DeleteSummary(2, 3, 1)


def test_soft_delete_user_cascades(sync_engine) -> None:
    from datetime import UTC, datetime

    from app.services import admin_ops

    with Session(sync_engine) as db:
        u = _user(db, "soft@example.com")
        d = admin_ops.create_diary(db, u, "D", "UTC")
        admin_ops.create_entry(db, d, date(2026, 1, 1), "E", None)
        admin_ops.soft_delete_user(db, u, datetime.now(UTC))
        db.commit()
        assert db.scalars(select(Diary.deleted_at)).one() is not None
        assert db.scalars(select(Entry.deleted_at)).one() is not None


def test_a_second_delete_does_not_move_the_date(sync_engine) -> None:
    """Row 142. Nor does it give one to an account deleted before there were dates."""
    from datetime import UTC, datetime, timedelta

    from app.services import admin_ops

    now = datetime.now(UTC)
    with Session(sync_engine) as db:
        new, old, own = (_user(db, f"{n}@example.com") for n in ("new", "old", "own"))
        old.deleted_at = now - timedelta(days=4)
        own.deleted_at, own.hard_delete_after = now, now + timedelta(days=1)
        db.commit()
        admin_ops.soft_delete_user(db, new, now)
        db.commit()
        for user, words in ((new, "It is erased on"), (own, "It is erased on"), (old, "no date")):
            before = (user.deleted_at, user.hard_delete_after, user.deleted_by_admin)
            with pytest.raises(admin_ops.AdminOpsError, match=words):
                admin_ops.soft_delete_user(db, user, now + timedelta(days=2))
            db.rollback()
            assert (user.deleted_at, user.hard_delete_after, user.deleted_by_admin) == before
        assert new.hard_delete_after == now + timedelta(days=7) and new.deleted_by_admin
        assert old.hard_delete_after is None


def test_run_hard_delete_serialises() -> None:
    from app.services import admin_ops

    spans: list[tuple[float, float]] = []

    async def work() -> None:
        start = time.monotonic()
        await asyncio.sleep(0.2)
        spans.append((start, time.monotonic()))

    threads = [threading.Thread(target=admin_ops.run_hard_delete, args=(work,)) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(spans) == 2
    (a0, a1), (b0, b1) = sorted(spans)
    assert b0 >= a1


def test_purge_smoke_full_delete_with_kept_pictures_only(sync_engine) -> None:
    """Row 94: an icon in use but a kept picture stored still needs the storage scrub."""
    from app.models import UserAvatar
    from app.services import admin_ops

    with Session(sync_engine) as db:
        u = _user(db, "smoke+1700000094@example.com", avatar_icon="cat")
        uid = u.id
        db.add(UserAvatar(user_id=uid, s3_key=f"{uid}/avatar/k.jpg", dek_ciphertext=b"w"))
        db.commit()
        total, full = admin_ops.purge_smoke(db)
    assert total == 1
    assert full == [uid]
