"""The Mailbox's short browser and country texts (tracker row 123)."""

from __future__ import annotations

import pytest

from app.admin.sender import browser_name, country_label

_IPHONE = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_5 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko)"
)
_WIN = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko)"
_ANDROID = "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko)"
_MAC = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko)"


@pytest.mark.parametrize(
    ("user_agent", "expected"),
    [
        (f"{_IPHONE} Version/18.5 Mobile/15E148 Safari/604.1", "Safari on iPhone"),
        (f"{_IPHONE} CriOS/138.0.7204.119 Mobile/15E148 Safari/604.1", "Chrome on iPhone"),
        (f"{_ANDROID} Chrome/138.0.0.0 Mobile Safari/537.36", "Chrome on Android"),
        (f"{_WIN} Chrome/138.0.0.0 Safari/537.36", "Chrome on Windows"),
        (f"{_WIN} Chrome/138.0.0.0 Safari/537.36 Edg/138.0.0.0", "Edge on Windows"),
        (
            "Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0",
            "Firefox on Linux",
        ),
        (f"{_MAC} Version/18.5 Safari/605.1.15", "Safari on Mac"),
        (None, "browser not recorded"),
        ("curl/8.0", "unknown browser"),
    ],
)
def test_browser_name(user_agent, expected):
    assert browser_name(user_agent) == expected


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("US", "US"),
        (None, "country not recorded"),
        ("XX", "unknown country"),
        ("T1", "Tor network"),
    ],
)
def test_country_label(code, expected):
    assert country_label(code) == expected
