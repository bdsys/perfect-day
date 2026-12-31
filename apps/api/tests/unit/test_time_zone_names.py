"""Diaries and entries accept every name pytz has. The server's Debian leaves older ones out
("Asia/Calcutta", "Europe/Kiev"), and then a party or a download of such a diary failed."""

from __future__ import annotations

import zoneinfo

import pytest
import pytz


@pytest.fixture
def without_the_computers_own_list():
    """Developers' computers often have all names, so look only at what we install."""
    zoneinfo.reset_tzpath(to=[])
    zoneinfo.ZoneInfo.clear_cache()
    yield
    zoneinfo.reset_tzpath()
    zoneinfo.ZoneInfo.clear_cache()


def test_every_zone_we_accept_can_be_read(without_the_computers_own_list):
    missing = []
    for name in sorted(pytz.all_timezones_set):
        try:
            zoneinfo.ZoneInfo(name)
        except zoneinfo.ZoneInfoNotFoundError:
            missing.append(name)
    assert missing == []
