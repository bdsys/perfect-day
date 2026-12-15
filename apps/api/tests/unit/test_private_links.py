"""Row 107: Perfect Day's own private links never reach the AI; nothing else is touched."""

from __future__ import annotations

import pytest

from app.services.private_links import strip_private_links

HOST = "https://perfectday.andrewlass.com"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # The line our own calendar file and Google Calendar form put in an event's notes.
        (
            f"Bring socks\n\nThe invitation always has the latest details: {HOST}/p/Ab-c_9xyz",
            "Bring socks\n\nThe invitation always has the latest details:",
        ),
        # A guest's private RSVP link, with its secret in the fragment.
        (f"my answer {HOST}/p/tok123#rsvp=s3cret ok", "my answer ok"),
        (f"photos: {HOST}/s/tokABC", "photos:"),
        (f"join us {HOST}/invite/inv-tok?x=1 please", "join us please"),
        # No scheme, other case, http.
        ("see perfectday.andrewlass.com/p/tok", "see"),
        ("see HTTPS://PerfectDay.AndrewLass.com/P/tok", "see"),
        ("see http://perfectday.andrewlass.com/p/tok", "see"),
        # In brackets or quotes: the bracket or quote stays.
        (f"(link: {HOST}/p/tok) done", "(link: ) done"),
        (f'"{HOST}/p/tok"', '""'),
        # Two in one text.
        (f"{HOST}/p/a and {HOST}/s/b", "and"),
    ],
)
def test_private_links_are_removed(text, expected):
    assert strip_private_links(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "Zoom: https://zoom.us/j/123 bring snacks",
        # Our public pages are not secrets.
        f"Sign up at {HOST}/register or {HOST}/plans",
        f"{HOST}/",
        # Another site's /p/ path, and look-alike hosts.
        "https://example.com/p/tok",
        "https://notperfectday.andrewlass.com/p/tok",
        "https://x.perfectday.andrewlass.com/p/tok",
        "https://perfectday-api.andrewlass.com/p/tok",
        # A path with no token after it.
        f"{HOST}/p/",
        "",
        "Line one\n  indented line two",
    ],
)
def test_everything_else_is_left_alone(text):
    assert strip_private_links(text) == text


def test_the_configured_web_host_is_matched_too(monkeypatch):
    from app.core import config
    from app.services import private_links

    settings = config.get_settings()
    monkeypatch.setattr(settings, "cors_origins", ["http://localhost:3000"])
    private_links._pattern.cache_clear()
    assert strip_private_links("dev http://localhost:3000/p/tok") == "dev"
    assert (
        strip_private_links("other http://localhost:3001/p/tok")
        == "other http://localhost:3001/p/tok"
    )
