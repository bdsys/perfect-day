"""Which files are the same photo. An iPhone writes a new code into the camera maker's note each
time a photo is picked in a browser (seen 2026-12-27: 27 bytes in 2.9 MB), so comparing whole
files would never recognise one."""

from __future__ import annotations

import io

import piexif
import pytest
from PIL import Image

from app.services.photos import what_makes_a_photo

HERE = {
    piexif.GPSIFD.GPSLatitudeRef: b"N",
    piexif.GPSIFD.GPSLatitude: ((47, 1), (0, 1), (0, 1)),
    piexif.GPSIFD.GPSLongitudeRef: b"E",
    piexif.GPSIFD.GPSLongitude: ((8, 1), (0, 1), (0, 1)),
}


def photo(note=b"A" * 36, taken=b"2025:08:14 13:45:00", gps=HERE, turned=1, colour=(255, 0, 0)):
    exif = {
        "0th": {piexif.ImageIFD.Orientation: turned},
        "Exif": {piexif.ExifIFD.DateTimeOriginal: taken, piexif.ExifIFD.MakerNote: note},
        "GPS": gps,
    }
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), colour).save(buf, format="JPEG", exif=piexif.dump(exif))
    return buf.getvalue()


def test_the_makers_note_does_not_make_it_another_photo():
    one, two = photo(note=b"A" * 36), photo(note=b"B" * 36)
    assert one != two
    assert what_makes_a_photo(one) == what_makes_a_photo(two)
    assert what_makes_a_photo(one) == what_makes_a_photo(photo(note=b"a longer note" * 9))


@pytest.mark.parametrize(
    "other",
    [
        photo(colour=(0, 0, 255)),
        photo(turned=6),
        photo(taken=b"2025:08:14 13:45:01"),
        photo(gps={}),
        photo() + b"\0",
    ],
    ids=["the picture", "which way up", "when", "where", "something after the picture"],
)
def test_what_a_person_would_see_or_we_use_does(other):
    assert what_makes_a_photo(photo()) != what_makes_a_photo(other)


def test_a_file_we_cannot_take_apart_counts_whole():
    png = io.BytesIO()
    Image.new("RGB", (8, 8)).save(png, format="PNG")
    cut_off = photo()[:200]
    broken = (cut_off, b"", b"\xff\xd8\xff", b"\xff\xd8\xff\xe1\x00\x00", b"no picture")
    for data in (png.getvalue(), *broken):
        assert what_makes_a_photo(data) == data
