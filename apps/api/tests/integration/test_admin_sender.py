"""What the Mailbox looks up about a message's sender (tracker row 123)."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import event
from sqlalchemy.orm import Session

from app.admin.sender import DiaryScan, SenderAccount, sender_accounts
from app.models import Diary, DiaryPermission, Entry, OAuthToken, ScanRun
from tests.integration.admin_helpers import make_admin

NOW = datetime.now(UTC)
CALENDAR = ["calendar.readonly"]


def _user(sync_engine, email: str) -> uuid.UUID:
    return make_admin(sync_engine, email=email, is_admin=False)


def _add(sync_engine, *rows) -> None:
    with Session(sync_engine) as db:
        for row in rows:  # one at a time, so a diary is there before what points at it
            db.add(row)
            db.flush()
        db.commit()


def _diary(owner: uuid.UUID, name: str = "Trips", **kw) -> Diary:
    did = uuid.uuid4()
    return Diary(id=did, owner_user_id=owner, name=name, slug=str(did), timezone="UTC", **kw)


def _entry(diary: Diary, status: str, **kw) -> Entry:
    return Entry(
        id=uuid.uuid4(), diary_id=diary.id, entry_date=date(2026, 12, 1), status=status,
        created_by="manual", **kw,
    )  # fmt: skip


def _scan(diary: Diary, status: str, ago: timedelta = timedelta(0), errors=None) -> ScanRun:
    return ScanRun(
        id=uuid.uuid4(), diary_id=diary.id, triggered_by="beat", started_at=NOW - ago,
        status=status, errors=errors,
    )  # fmt: skip


def _token(user: uuid.UUID, scopes=CALENDAR, revoked_at=None) -> OAuthToken:
    return OAuthToken(
        id=uuid.uuid4(), user_id=user, provider="google", access_token_ciphertext=b"x",
        scopes_granted=scopes, revoked_at=revoked_at,
    )  # fmt: skip


def _look_up(sync_engine, user: uuid.UUID) -> SenderAccount:
    with Session(sync_engine) as db:
        return sender_accounts(db, [user])[user]


def test_counts_leave_out_what_is_deleted(sync_engine):
    u = _user(sync_engine, "counts@example.com")
    a, b, gone = _diary(u, "A"), _diary(u, "B"), _diary(u, "Gone", deleted_at=NOW)
    _add(
        sync_engine, a, b, gone,
        _entry(a, "published"), _entry(a, "published"), _entry(b, "published"),
        _entry(b, "draft"), _entry(a, "published", deleted_at=NOW), _entry(gone, "published"),
    )  # fmt: skip

    got = _look_up(sync_engine, u)

    assert (len(got.diaries), got.published, got.drafts) == (2, 3, 1)


def test_shares_each_way(sync_engine):
    u = _user(sync_engine, "shares@example.com")
    other = _user(sync_engine, "other@example.com")
    third = _user(sync_engine, "third@example.com")
    shared, alone = _diary(u, "Shared"), _diary(u, "Alone")
    theirs, gone = _diary(other, "Theirs"), _diary(other, "Gone", deleted_at=NOW)

    def allow(d, who):
        return DiaryPermission(id=uuid.uuid4(), diary_id=d.id, user_id=who, role="viewer")

    _add(
        sync_engine, shared, alone, theirs, gone,
        allow(shared, other), allow(shared, third), allow(theirs, u), allow(gone, u),
    )  # fmt: skip

    got = _look_up(sync_engine, u)

    assert (got.shares, got.shared_with_them) == (1, 1)


def test_the_latest_scan_and_its_message(sync_engine):
    u = _user(sync_engine, "scan@example.com")
    d, never = _diary(u, "Trips"), _diary(u, "Never scanned")
    errors = [{"source": "rules", "message": "Couldn't check", "detail": "SECRET"}]
    _add(
        sync_engine, d, never,
        _scan(d, "failed", errors=errors), _scan(d, "success", ago=timedelta(hours=1)),
    )  # fmt: skip

    got = _look_up(sync_engine, u)

    assert got.diaries == (
        DiaryScan("Never scanned", None, None, ()),
        DiaryScan("Trips", NOW, "failed", ("Couldn't check",)),
    )
    assert "SECRET" not in repr(got)


@pytest.mark.parametrize("errors", [None, [], [{}], [{"source": "rules"}]])
def test_a_scan_without_messages(sync_engine, errors):
    u = _user(sync_engine, "quiet@example.com")
    d = _diary(u)
    _add(sync_engine, d, _scan(d, "running", errors=errors))

    [got] = _look_up(sync_engine, u).diaries

    assert (got.status, got.problems) == ("running", ())


def test_calendar_states(sync_engine):
    never = _user(sync_engine, "never@example.com")
    on = _user(sync_engine, "on@example.com")
    lost = _user(sync_engine, "lost@example.com")
    _add(sync_engine, _token(on), _token(lost, revoked_at=NOW))

    with Session(sync_engine) as db:
        got = sender_accounts(db, [never, on, lost])

    assert (got[never].calendar, got[never].calendar_lost_at) == ("none", None)
    assert (got[on].calendar, got[on].calendar_lost_at) == ("connected", None)
    assert (got[lost].calendar, got[lost].calendar_lost_at) == ("lost", NOW)


def test_an_account_with_nothing(sync_engine):
    u = _user(sync_engine, "nothing@example.com")
    assert _look_up(sync_engine, u) == SenderAccount("none", None, 0, 0, 0, 0, ())


def test_nobody_asked_for(sync_engine):
    with Session(sync_engine) as db:
        assert sender_accounts(db, []) == {}


def _queries(sync_engine, users) -> int:
    seen: list[str] = []

    def note(conn, cursor, statement, *rest):
        seen.append(statement)

    event.listen(sync_engine, "before_cursor_execute", note)
    try:
        with Session(sync_engine) as db:
            assert set(sender_accounts(db, users)) == set(users)
    finally:
        event.remove(sync_engine, "before_cursor_execute", note)
    return len(seen)


def test_query_count_does_not_grow(sync_engine):
    def people(n, diaries, tag):
        ids = [_user(sync_engine, f"{tag}{i}@example.com") for i in range(n)]
        for u in ids:
            ds = [_diary(u, f"D{i}") for i in range(diaries)]
            _add(sync_engine, *ds, *[_scan(d, "success") for d in ds], _token(u))
        return ids

    one = _queries(sync_engine, people(1, 1, "one"))
    many = _queries(sync_engine, people(5, 4, "many"))

    assert many == one
