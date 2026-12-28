"""Unit tests: email templates (row 127)."""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from app.services.email.templates import (
    Rendered,
    RoundupLine,
    account_last_chance,
    account_restore,
    confirm_email,
    google_only,
    moment,
    password_reset,
    weekly_roundup,
)

FOOTER = "Replies to this address aren't read. To reach us, use Contact on the site."
LINK = "https://perfectday.andrewlass.com/confirm/abc123"


def _check_common(r: Rendered, link: str) -> None:
    assert link in r.text
    assert f'href="{link}"' in r.html
    assert FOOTER in r.text
    assert FOOTER.replace("'", "&#x27;") in r.html or FOOTER in r.html


def test_confirm_email() -> None:
    r = confirm_email(LINK)
    assert r.subject == "Confirm your email for Perfect Day"
    _check_common(r, LINK)
    assert "7 days" in r.text and "7 days" in r.html


def test_password_reset() -> None:
    link = "https://perfectday.andrewlass.com/reset/xyz"
    r = password_reset(link)
    assert r.subject == "Reset your Perfect Day password"
    _check_common(r, link)
    assert "an hour" in r.text and "an hour" in r.html


def test_account_restore() -> None:
    link = "https://perfectday.andrewlass.com/restore/xyz"
    r = account_restore(link, "December 29 at 9:04 AM PST")
    assert r.subject == "Your Perfect Day account is set to be deleted"
    _check_common(r, link)
    assert f"\n\n{link}\n\n" in r.text  # on its own line, so mail apps link all of it
    for body in (r.text, r.html):
        assert "December 29 at 9:04 AM PST" in body
        assert "Forgot your password? Restore first, then use Forgot password" in body


def test_account_last_chance() -> None:
    link = "https://perfectday.andrewlass.com/restore/xyz"
    r = account_last_chance(link, "December 29 at 9:04 AM PST")
    assert r.subject == "Last chance to restore your Perfect Day account"
    _check_common(r, link)
    assert f"\n\n{link}\n\n" in r.text
    for body in (r.text, r.html):
        assert "December 29 at 9:04 AM PST" in body
        assert "Forgot your password? Restore first, then use Forgot password" in body
        # Nothing that stops being true if the email is late.
        assert "tomorrow" not in body.lower() and "hours" not in body


@pytest.mark.parametrize(
    ("zone", "want"),
    [
        ("America/Los_Angeles", "December 29 at 9:04 AM PST"),
        ("UTC", "December 29 at 5:04 PM UTC"),
        ("America/Sao_Paulo", "December 29 at 2:04 PM UTC-03"),
        ("Pacific/Auckland", "December 30 at 6:04 AM NZDT"),
    ],
)
def test_moment(zone: str, want: str) -> None:
    assert moment(datetime(2026, 12, 29, 17, 4, tzinfo=UTC).astimezone(ZoneInfo(zone))) == want


def test_google_only() -> None:
    link = "https://perfectday.andrewlass.com/signin"
    r = google_only(link)
    assert r.subject == "Signing in to Perfect Day"
    _check_common(r, link)
    assert "Google" in r.text


def test_weekly_roundup() -> None:
    open_link = "https://perfectday.andrewlass.com/diaries"
    unsub = "https://perfectday-api.andrewlass.com/unsub?t=1&u=2"
    lines = [RoundupLine("From Andrew: 3 new entries."), RoundupLine("Your diary: 2 drafts.")]
    r = weekly_roundup(lines, open_link, unsub)
    assert r.subject == "This week on Perfect Day"
    _check_common(r, open_link)
    for ln in lines:
        assert ln.text in r.text and ln.text in r.html
    assert unsub in r.text
    assert "t=1&amp;u=2" in r.html  # escaped in the attribute


def test_html_escapes_line_text() -> None:
    r = weekly_roundup([RoundupLine("From <b>: 1 entry")], "https://x/y", "https://x/u")
    assert "From &lt;b&gt;" in r.html
    assert "<b>" not in r.html
