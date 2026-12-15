"""Where the admin cards' data comes from (tracker row 62)."""

from __future__ import annotations

import socket
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.orm import Session

from app.models import Diary, Entry, LLMGeneration, OAuthToken, ScanRun, User

NOW = datetime.now(UTC)


def _user(db: Session, email: str, **kw) -> User:
    u = User(id=uuid.uuid4(), email=email, **kw)
    db.add(u)
    db.flush()
    return u


def _diary(db: Session, user: User, **kw) -> Diary:
    d = Diary(id=uuid.uuid4(), owner_user_id=user.id, name=kw.pop("name", "D"),
              slug=uuid.uuid4().hex[:8], timezone="UTC", **kw)
    db.add(d)
    db.flush()
    return d


def test_garage_info_reads_real_garage(s3_server, s3_client, photos_bucket):
    from app.admin.sources import garage_info

    s3_client.put_object(Bucket=photos_bucket, Key=f"probe/{uuid.uuid4()}", Body=b"x" * 100)
    info = None
    for _ in range(20):  # Garage's bucket counters catch up asynchronously
        info = garage_info(s3_server.admin_url(), s3_server.admin_token, photos_bucket)
        if info and info.objects >= 1:
            break
        time.sleep(0.5)
    assert info is not None
    assert info.healthy
    assert info.objects >= 1
    assert info.bytes > 0
    assert info.disk_total > 0
    assert 0 <= info.disk_free <= info.disk_total


def test_garage_info_none_with_bad_token(s3_server, photos_bucket):
    from app.admin.sources import garage_info

    assert garage_info(s3_server.admin_url(), "wrong", photos_bucket) is None


def test_garage_info_none_when_unreachable():
    from app.admin.sources import garage_info

    assert garage_info("http://127.0.0.1:9", "t", "photos") is None


@pytest.fixture
def silent_server():
    """Accepts connections and never answers."""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(5)
    held: list[socket.socket] = []
    stop = threading.Event()

    def accept():
        sock.settimeout(0.2)
        while not stop.is_set():
            try:
                conn, _ = sock.accept()
                held.append(conn)
            except OSError:
                continue

    t = threading.Thread(target=accept, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{sock.getsockname()[1]}"
    stop.set()
    t.join()
    for c in held:
        c.close()
    sock.close()


def test_probe_http_times_out(silent_server):
    from app.admin.sources import probe_http

    start = time.monotonic()
    assert probe_http(silent_server + "/readyz") is False
    assert time.monotonic() - start < 3


def test_garage_info_times_out(silent_server):
    from app.admin.sources import garage_info

    start = time.monotonic()
    assert garage_info(silent_server, "t", "photos") is None
    assert time.monotonic() - start < 7  # three calls at most, 2 s each


def test_overdue_lists_user_3h_past_not_1h_past(sync_engine):
    from app.admin.sources import overdue_deletes

    with Session(sync_engine) as db:
        _user(db, "late@example.com", deleted_at=NOW - timedelta(days=8),
              hard_delete_after=NOW - timedelta(hours=3))
        _user(db, "soon@example.com", deleted_at=NOW - timedelta(days=8),
              hard_delete_after=NOW - timedelta(hours=1))
        db.commit()
        rows = overdue_deletes(db, NOW)
    assert [(r.kind, r.label) for r in rows] == [("user", "late@example.com")]


def test_overdue_lists_diary(sync_engine):
    from app.admin.sources import overdue_deletes

    with Session(sync_engine) as db:
        u = _user(db, "owner@example.com")
        _diary(db, u, name="Old diary", deleted_at=NOW - timedelta(days=8),
               hard_delete_after=NOW - timedelta(hours=5))
        db.commit()
        rows = overdue_deletes(db, NOW)
    assert [(r.kind, r.label) for r in rows] == [("diary", "Old diary")]


def test_people_stats_excludes_admin_and_smoke(sync_engine):
    from app.admin.sources import people_stats

    with Session(sync_engine) as db:
        _user(db, "a@example.com")
        _user(db, "b@example.com", subscription_tier="plus")
        _user(db, "c@example.com", deleted_at=NOW, hard_delete_after=NOW + timedelta(days=5))
        _user(db, "op@example.com", is_admin=True)
        _user(db, "smoke+1700000000@example.com")
        db.commit()
        stats = people_stats(db, NOW)
    # Live accounts by plan; the one waiting to be deleted is counted on its own.
    assert stats.by_plan == {"free": 1, "plus": 1}
    assert stats.signups_7d == 3
    assert stats.signups_30d == 3
    assert stats.pending_deletion == 1


def test_scan_ai_stats_counts_window(sync_engine):
    from app.admin.sources import scan_ai_stats

    with Session(sync_engine) as db:
        u = _user(db, "s@example.com")
        d = _diary(db, u)
        for hours, status in [(23, "failed"), (25, "failed"), (2, "partial"), (1, "success")]:
            db.add(ScanRun(diary_id=d.id, triggered_by="beat", status=status,
                           started_at=NOW - timedelta(hours=hours)))
        db.add(OAuthToken(user_id=u.id, provider="google", access_token_ciphertext=b"x",
                          scopes_granted=[], revoked_at=NOW - timedelta(days=2)))
        e = Entry(id=uuid.uuid4(), diary_id=d.id, entry_date=NOW.date(), status="draft",
                  created_by="manual", body_source="fallback")
        db.add(e)
        db.flush()
        for status in ["success", "success", "failed"]:
            db.add(LLMGeneration(entry_id=e.id, model="m", prompt_hash="h", status=status,
                                 mode="events"))
        db.commit()
        stats = scan_ai_stats(db, NOW)
    assert stats.failed_scans_24h == 1
    assert stats.partial_scans_24h == 1
    assert stats.dropped_google_7d == 1
    assert stats.ai_drafts_month == 2
    assert stats.ai_failed_month == 1


def test_beat_fresh_stale_after_15_minutes(redis_container):
    import redis

    from app.admin.sources import HEARTBEAT_KEY, beat_fresh

    r = redis.Redis.from_url(
        f"redis://{redis_container.get_container_host_ip()}"
        f":{redis_container.get_exposed_port(6379)}/0"
    )
    r.set(HEARTBEAT_KEY, (NOW - timedelta(minutes=14)).isoformat())
    assert beat_fresh(r, NOW)
    r.set(HEARTBEAT_KEY, (NOW - timedelta(minutes=16)).isoformat())
    assert not beat_fresh(r, NOW)
    r.set(HEARTBEAT_KEY, "garbage")
    assert not beat_fresh(r, NOW)
    r.delete(HEARTBEAT_KEY)
    assert not beat_fresh(r, NOW)


def test_gateway_drafts_day_counts_only_recent_gateway_successes(sync_engine):
    from app.admin.sources import gateway_drafts_day

    with Session(sync_engine) as db:
        u = _user(db, "g@example.com")
        d = _diary(db, u)
        e = Entry(id=uuid.uuid4(), diary_id=d.id, entry_date=NOW.date(), status="draft",
                  created_by="manual", body_source="fallback")
        db.add(e)
        db.flush()
        rows = [
            ("gateway:laptop-perfect-day", "success", 1),
            ("gateway:laptop-perfect-day", "success", 23),
            ("gateway:laptop-perfect-day", "success", 25),  # too old
            ("gateway:laptop-perfect-day", "failed", 1),  # not a success
            ("claude-opus-5-5", "success", 1),  # not the gateway
        ]
        for model, status, hours in rows:
            db.add(LLMGeneration(entry_id=e.id, model=model, prompt_hash="h", status=status,
                                 mode="events", created_at=NOW - timedelta(hours=hours)))
        db.commit()
        assert gateway_drafts_day(db, NOW) == 2


def test_place_list_info_reads_the_status_row(sync_engine):
    """Row 89: the Site card's town list line comes from place_list_status."""
    from app.admin.sources import place_list_info
    from app.models import PlaceListStatus

    with Session(sync_engine) as db:
        empty = place_list_info(db)
        assert empty.row_count is None and empty.loaded_at is None
        assert empty.max_age_days == 30
        when = datetime(2026, 12, 15, 12, tzinfo=UTC)
        db.add(PlaceListStatus(id=1, row_count=172_415, loaded_at=when, last_error="HTTP 503"))
        db.commit()
        got = place_list_info(db)
    assert got.row_count == 172_415
    assert got.loaded_at == when
    assert got.last_error == "HTTP 503"
