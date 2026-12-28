"""When a photo was taken. A file that says its time zone, or the GPS time beside its own
clock, is believed. Any other is read in the zone it is given (the diary's or the person's),
and that zone never changes what the photo is recognised by."""

from __future__ import annotations

import io
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest
from PIL import Image

from app.services.guest_photos import reencode_guest_photo
from app.services.photos import parse_exif, what_makes_a_photo

PACIFIC = ZoneInfo("America/Los_Angeles")
MORNING = "2026:03:14 06:30:00"


def photo(
    taken: str | None = MORNING,
    offset: str | None = None,
    gps: tuple[str, tuple] | None = None,
    *,
    changed: str | None = None,
    changed_offset: str | None = None,
    status: str | None = None,
    fmt: str = "JPEG",
) -> bytes:
    exif = Image.Exif()
    ifd = exif.get_ifd(0x8769)
    if changed is not None:
        exif[306] = changed  # DateTime
    if changed_offset is not None:
        ifd[36880] = changed_offset  # OffsetTime
    if taken is not None:
        ifd[36867] = taken  # DateTimeOriginal
    if offset is not None:
        ifd[36881] = offset  # OffsetTimeOriginal
    if gps is not None:
        exif.get_ifd(0x8825).update({29: gps[0], 7: gps[1]})  # GPSDateStamp, GPSTimeStamp
    if status is not None:
        exif.get_ifd(0x8825)[9] = status  # GPSStatus
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), (255, 0, 0)).save(buf, fmt, exif=exif.tobytes())
    return buf.getvalue()


def when(data: bytes, zone=PACIFIC) -> datetime | None:
    return parse_exif(data, zone)["taken_at"]


@pytest.mark.parametrize("fmt", ["JPEG", "HEIF", "PNG"])
def test_a_time_with_no_zone_is_read_in_the_zone_given(fmt):
    taken = when(photo(fmt=fmt))
    assert taken == datetime(2026, 3, 14, 13, 30, tzinfo=UTC)
    assert taken.astimezone(PACIFIC).date().isoformat() == "2026-03-14"


def test_with_no_zone_known_it_is_read_as_utc():
    assert when(photo(), None) == datetime(2026, 3, 14, 6, 30, tzinfo=UTC)


@pytest.mark.parametrize(
    ("offset", "hour"), [("+01:00", 5), ("-03:00", 9), ("+00:00", 6), ("Z", 6)]
)
def test_the_files_own_zone_wins(offset, hour):
    gps = ("2026:03:14", (13.0, 30.0, 0.0))
    assert when(photo(offset=offset, gps=gps)) == datetime(2026, 3, 14, hour, 30, tzinfo=UTC)


@pytest.mark.parametrize("offset", ["   :  ", "", "+99:00", "home"])
def test_a_zone_left_blank_or_broken_counts_as_none(offset):
    assert when(photo(offset=offset)) == datetime(2026, 3, 14, 13, 30, tzinfo=UTC)


def test_a_file_with_only_the_time_it_was_changed():
    data = photo(taken=None, changed=MORNING)
    assert when(data) == datetime(2026, 3, 14, 13, 30, tzinfo=UTC)
    data = photo(taken=None, changed=MORNING, changed_offset="+01:00")
    assert when(data) == datetime(2026, 3, 14, 5, 30, tzinfo=UTC)


@pytest.mark.parametrize(
    ("day", "clock", "hour", "minute"),
    [
        ("2026:03:14", (5.0, 30.0, 0.0), 5, 30),  # taken in Paris, an hour ahead
        ("2026:03:14", (5.0, 29.0, 12.0), 5, 30),  # the last fix is a little older
        ("2026:03:14", (0.0, 45.0, 0.0), 0, 45),  # Kathmandu, 5 h 45 ahead
        ("2026:03:13", (17.0, 30.0, 0.0), 17, 30),  # Auckland: still the day before in UTC
    ],
)
def test_the_gps_time_gives_the_zone(day, clock, hour, minute):
    taken = when(photo(gps=(day, clock)))
    assert taken == datetime(2026, 3, int(day[-2:]), hour, minute, tzinfo=UTC)


@pytest.mark.parametrize(
    ("day", "clock", "status"),
    [
        ("2006:07:29", (5.0, 30.0, 0.0), None),  # a receiver that lost count of the weeks
        ("2026:03:14", (5.0, 23.0, 0.0), None),  # an old fix: no zone is 1 h 07 ahead
        ("2026:03:14", (5.0, 30.0, 0.0), "V"),  # the camera says it had no fix
        ("0000:00:00", (0.0, 0.0, 0.0), None),
        ("2026:03:14", (99.0, 99.0, 99.0), None),
        ("2026:03:14", (5.0,), None),
    ],
)
def test_a_gps_time_that_cannot_be_right_is_left_out(day, clock, status):
    data = photo(gps=(day, clock), status=status)
    assert when(data) == datetime(2026, 3, 14, 13, 30, tzinfo=UTC)


def test_the_hour_the_clocks_change():
    # 2:30 never came on 8 March 2026, and 1:30 came twice on 1 November.
    assert when(photo("2026:03:08 02:30:00")) == datetime(2026, 3, 8, 10, 30, tzinfo=UTC)
    assert when(photo("2026:11:01 01:30:00")) == datetime(2026, 11, 1, 8, 30, tzinfo=UTC)


@pytest.mark.parametrize("taken", ["0000:00:00 00:00:00", "    :  :     :  :  ", "yesterday"])
def test_no_time_at_all(taken):
    assert when(photo(taken)) is None


@pytest.mark.parametrize("zone", [PACIFIC, ZoneInfo("Pacific/Auckland")])
@pytest.mark.parametrize("taken", ["0001:01:01 00:00:00", "9999:12:31 23:59:59"])
def test_a_time_at_the_edge_of_the_calendar_does_not_fail(taken, zone):
    when(photo(taken), zone)


def test_a_guests_photo_is_read_in_the_zone_given():
    assert reencode_guest_photo(photo(), PACIFIC)[1] == datetime(2026, 3, 14, 13, 30, tzinfo=UTC)


# What the code before time zones made of each file (written against 79afb4e6). A photo in
# someone's library was given its fingerprint then: a change here stores it a second time.
@pytest.mark.parametrize(
    ("data", "start"),
    [
        (photo(), b"1|2026-03-14 06:30:00+00:00|None|None|"),
        (photo(offset="+13:00"), b"1|2026-03-14 06:30:00+13:00|None|None|"),
        (photo(offset="-03:30"), b"1|2026-03-14 06:30:00-03:30|None|None|"),
        (photo(offset="Z"), b"1|2026-03-14 06:30:00+00:00|None|None|"),
        (photo(offset="   :  "), b"1|None|None|None|"),
        (photo(offset="+99:00"), b"1|None|None|None|"),
        (
            photo(gps=("2026:03:14", (5.0, 30.0, 0.0))),
            b"1|2026-03-14 06:30:00+00:00|None|None|",
        ),
        (
            photo(taken=None, changed=MORNING, changed_offset="+01:00"),
            b"1|2026-03-14 06:30:00+00:00|None|None|",
        ),
        (photo("2026:03:08 02:30:00"), b"1|2026-03-08 02:30:00+00:00|None|None|"),
        (photo("0001:01:01 00:00:00"), b"1|0001-01-01 00:00:00+00:00|None|None|"),
        (photo("yesterday"), b"1|None|None|None|"),
    ],
)
def test_a_photo_is_recognised_as_before(data, start):
    made = what_makes_a_photo(data)
    assert made.startswith(start)
    assert made[len(start) :][:1] == b"\xff"
