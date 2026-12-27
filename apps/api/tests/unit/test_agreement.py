"""Which accounts are asked to accept the terms again (tracker row 133)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.core import agreement
from app.core.agreement import (
    CHANGES,
    Change,
    accepted_version,
    ai_allowed,
    latest_version,
    missed_changes,
    must_agree,
)
from app.core.ai_agreement import AI_TERMS_VERSION
from app.models import User

AT = datetime(2026, 12, 16, tzinfo=UTC)


def account(version: str | None = AI_TERMS_VERSION, change: int | None = None, at=AT) -> User:
    return User(
        email="a@example.com", ai_agreed_at=at, ai_agreement_version=version, agreed_change=change
    )


@pytest.fixture
def changes(monkeypatch):
    """Later changes, numbered from 2: for each, whether it is about the AI."""

    def use(*about_ai: bool) -> None:
        later = [Change(i, f"Change {i}.", ai) for i, ai in enumerate(about_ai, start=2)]
        monkeypatch.setattr(agreement, "CHANGES", (CHANGES[0], *later))

    return use


def test_the_list_is_numbered_in_order_with_a_sentence_each():
    """A gap or a repeated number would leave people out, or ask them about nothing."""
    assert [c.version for c in CHANGES] == list(range(1, len(CHANGES) + 1))
    for c in CHANGES:
        assert c.text == c.text.strip()
        assert c.text.endswith(".")
        assert "\n" not in c.text


def test_the_first_change_is_the_terms_and_leaves_the_ai_going():
    assert CHANGES[0].about_ai is False


@pytest.mark.parametrize(
    ("version", "asked"),
    [
        ("2026-12-15", True),
        ("2026-12-22", True),
        ("2026-12-23", False),  # the first day one box covered all three
        ("2026-12-24", False),
        (AI_TERMS_VERSION, False),
        ("2027-01-01", False),
        (None, True),  # agreed, and which version is lost
        ("", True),
        ("unknown", True),  # sorts after any date: must not count as one
        ("2026-12-23 ", True),
    ],
)
def test_accounts_from_before_the_list(version, asked):
    user = account(version)
    assert must_agree(user) is asked
    assert [c.version for c in missed_changes(user)] == ([1] if asked else [])
    assert ai_allowed(user) is True  # drafts carry on either way


def test_an_account_that_never_agreed_has_missed_nothing_it_knew():
    user = account(None, at=None)
    assert must_agree(user) is True
    assert missed_changes(user) == []
    assert ai_allowed(user) is False


def test_an_agreement_taken_back_in_the_database_counts_as_none():
    user = account(None, change=1, at=None)
    assert accepted_version(user) == 0
    assert must_agree(user) is True


def test_whoever_missed_several_sees_them_all(changes):
    changes(False, False)
    texts = [c.text for c in missed_changes(account("2026-12-16"))]
    assert texts == [CHANGES[0].text, "Change 2.", "Change 3."]
    assert [c.version for c in missed_changes(account())] == [2, 3]
    assert [c.version for c in missed_changes(account(change=2))] == [3]
    assert not must_agree(account(change=3))


def test_the_ai_waits_only_for_a_change_about_it(changes):
    changes(False, True)
    assert ai_allowed(account(change=1)) is False
    assert ai_allowed(account(change=2)) is False
    assert ai_allowed(account(change=3)) is True
    changes(True, False)
    assert ai_allowed(account(change=1)) is False
    assert ai_allowed(account(change=2)) is True  # 3 waits, and isn't about the AI


def test_accepted_more_than_there_is_after_a_roll_back(changes):
    assert not must_agree(account(change=7))
    assert ai_allowed(account(change=7))


def test_an_empty_list_asks_nobody_who_agreed(monkeypatch):
    monkeypatch.setattr(agreement, "CHANGES", ())
    assert latest_version() == 0
    assert not must_agree(account("2026-12-16"))
    assert not must_agree(account(None))
    assert must_agree(account(None, at=None))
