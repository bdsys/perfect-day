"""Unit tests: the weekly round-up names keepers and counts things, nothing else (row 127).

Resend keeps a copy of every email for 30 days, so a diary's name, an entry's title,
place or text, and a child's name must never reach one. The database-backed version of
this check is `test_round_up_carries_no_diary_contents` (tests/integration/test_roundup.py).
"""

from __future__ import annotations

import uuid
from datetime import date

import pytest

from app.models import Diary, Entry, User
from app.services.email.roundup import (
    Tally,
    check_unsubscribe,
    compose_lines,
    roundup_email,
    unsubscribe_token,
)


def test_email_no_diary_contents() -> None:
    owner = User(id=uuid.uuid4(), email="andrew@example.com", display_name="Andrew")
    diary = Diary(
        id=uuid.uuid4(), owner_user_id=owner.id, name="Emma", slug="emma", subject_name="Emma"
    )
    entry = Entry(
        id=uuid.uuid4(),
        diary_id=diary.id,
        entry_date=date(2026, 12, 19),
        title="Emma's first swim",
        body_markdown="She kicked all the way across the pool.",
        location_name="Riverside Leisure Centre",
        status="published",
    )
    reader = uuid.uuid4()

    lines = compose_lines(
        Tally(diaries=1, drafts=2, comments=4),
        [(owner, Tally(diaries=1, entries=3, photos=7))],
    )
    rendered, headers = roundup_email(reader, lines)

    assert [ln.text for ln in lines] == [
        "From Andrew: 3 new entries and 7 photos.",
        "Your diary: 2 drafts waiting, 4 new comments.",
    ]
    blob = " ".join([rendered.subject, rendered.text, rendered.html, *headers, *headers.values()])
    for secret in ("Emma", entry.title, entry.body_markdown, entry.location_name, str(diary.id)):
        assert secret not in blob
    assert str(entry.id) not in blob


@pytest.mark.parametrize(
    ("own", "others", "expected"),
    [
        (Tally(), [], []),
        (Tally(diaries=1, drafts=1), [], ["Your diary: 1 draft waiting."]),
        (Tally(diaries=1, comments=1), [], ["Your diary: 1 new comment."]),
        (
            Tally(diaries=3, drafts=2, comments=5),
            [],
            ["Your 3 diaries: 2 drafts waiting, 5 new comments."],
        ),
        (Tally(), [(None, Tally(diaries=1, entries=1))], ["From Someone: 1 new entry."]),
        (
            Tally(),
            [("Mum", Tally(diaries=1, entries=2, photos=1))],
            ["From Mum: 2 new entries and 1 photo."],
        ),
        (
            Tally(),
            [("Mum", Tally(diaries=1, entries=1, drafts=1, comments=2))],
            ["From Mum: 1 new entry, 1 draft waiting, 2 new comments."],
        ),
        (Tally(), [("Mum", Tally(diaries=1))], []),
    ],
)
def test_compose_lines(own, others, expected) -> None:
    owners = [
        (User(id=uuid.uuid4(), email="x@example.com", display_name=name), t) for name, t in others
    ]
    assert [ln.text for ln in compose_lines(own, owners)] == expected


def test_followed_lines_sorted_by_name() -> None:
    zed = User(id=uuid.uuid4(), email="z@example.com", display_name="Zed")
    amy = User(id=uuid.uuid4(), email="a@example.com", display_name="Amy")
    one = Tally(diaries=1, entries=1)
    lines = compose_lines(Tally(), [(zed, one), (amy, one)])
    assert [ln.text for ln in lines] == ["From Amy: 1 new entry.", "From Zed: 1 new entry."]


def test_roundup_email_refuses_empty_lines() -> None:
    with pytest.raises(ValueError):
        roundup_email(uuid.uuid4(), [])


def test_unsubscribe_token_round_trip() -> None:
    a, b = uuid.uuid4(), uuid.uuid4()
    token = unsubscribe_token(a)
    assert token == unsubscribe_token(a)
    assert check_unsubscribe(a, token)
    assert not check_unsubscribe(b, token)
    assert not check_unsubscribe(a, token[:-1])
    assert not check_unsubscribe(a, "")
    assert not check_unsubscribe(a, "é" * len(token))
    assert all(c.isalnum() or c in "-_" for c in token)


def test_unsubscribe_token_depends_on_master_secret(monkeypatch) -> None:
    from app.core.config import get_settings

    a = uuid.uuid4()
    before = unsubscribe_token(a)
    monkeypatch.setenv("MASTER_SECRET", "c" * 64)
    get_settings.cache_clear()
    assert unsubscribe_token(a) != before
    assert not check_unsubscribe(a, before)
