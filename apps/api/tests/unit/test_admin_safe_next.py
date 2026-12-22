"""Where the admin panel may send someone after a form: its own pages only."""

from __future__ import annotations

import pytest

from app.admin.guards import safe_next


@pytest.mark.parametrize("url", ["/", "/users", "/users?x=1", "/diaries/abc/entries"])
def test_safe_next_keeps_local_paths(url):
    assert safe_next(url) == url


@pytest.mark.parametrize(
    "url",
    [None, "", "https://evil.example", "//evil.example", "/\\evil.example", "users"],
)
def test_safe_next_refuses_other_sites(url):
    assert safe_next(url) == "/"


# Browsers drop tabs and line breaks from an address, so "/<tab>/evil.example" can be read
# as "//evil.example": another site.
@pytest.mark.parametrize("url", ["/\t/evil.example", "/\n/evil.example", "/\r\n/evil.example"])
def test_safe_next_refuses_control_characters(url):
    assert safe_next(url) == "/"
