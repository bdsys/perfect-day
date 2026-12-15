"""Offline town list parsing and map squares (tracker row 89)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from app.services.places import PlaceListError, cell_of, iter_place_files

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "geonames"


def test_one_square_holds_nearby_points():
    assert cell_of(47.97, -122.21) == cell_of(47.99, -122.25)
    assert cell_of(47.97, -122.21) != cell_of(48.01, -122.21)


def test_squares_wrap_at_the_antimeridian():
    east, west = cell_of(10.0, 179.99), cell_of(10.0, -180.0)
    assert east % 3600 == 3599
    assert west % 3600 == 0
    assert east // 3600 == west // 3600
    assert cell_of(10.0, 180.0) == west


def test_rows_carry_state_in_the_us_and_country_elsewhere():
    rows = {r.name: r for r in iter_place_files(FIXTURES)}
    assert rows["Everett"].region == "Washington"
    assert rows["Everett"].country_code == "US"
    assert rows["Paris"].region == "France"
    assert rows["Apia"].region == "Samoa"
    assert rows["Seattle"].population == 749256


def test_a_missing_file_is_refused(tmp_path):
    for name in ("cities1000.txt", "admin1CodesASCII.txt"):
        shutil.copy(FIXTURES / name, tmp_path / name)
    with pytest.raises(PlaceListError):
        list(iter_place_files(tmp_path))


def test_a_row_that_does_not_parse_is_refused(tmp_path):
    for name in ("cities1000.txt", "admin1CodesASCII.txt", "countryInfo.txt"):
        shutil.copy(FIXTURES / name, tmp_path / name)
    with open(tmp_path / "cities1000.txt", "a") as f:
        f.write(
            "\t".join(
                [
                    "1",
                    "Bad",
                    "Bad",
                    "",
                    "north",
                    "-1",
                    "P",
                    "PPL",
                    "US",
                    "",
                    "WA",
                    "",
                    "",
                    "",
                    "5",
                    "",
                    "",
                    "",
                    "",
                ]
            )
            + "\n"
        )
    with pytest.raises(PlaceListError):
        list(iter_place_files(tmp_path))


def test_the_zip_is_read_when_present(tmp_path):
    import zipfile

    for name in ("admin1CodesASCII.txt", "countryInfo.txt"):
        shutil.copy(FIXTURES / name, tmp_path / name)
    with zipfile.ZipFile(tmp_path / "cities1000.zip", "w") as z:
        z.write(FIXTURES / "cities1000.txt", "cities1000.txt")
    assert len(list(iter_place_files(tmp_path))) == 8


def _copy_fixtures(into):
    for name in ("cities1000.txt", "admin1CodesASCII.txt", "countryInfo.txt"):
        shutil.copy(FIXTURES / name, into / name)


def test_a_damaged_zip_is_refused(tmp_path):
    """Row 89 review: a corrupted download must be a PlaceListError, never a crash."""
    import zipfile

    _copy_fixtures(tmp_path)
    (tmp_path / "cities1000.txt").unlink()
    with zipfile.ZipFile(tmp_path / "cities1000.zip", "w", zipfile.ZIP_DEFLATED) as z:
        z.write(FIXTURES / "cities1000.txt", "cities1000.txt")
    data = bytearray((tmp_path / "cities1000.zip").read_bytes())
    start = data.index(b"cities1000.txt") + len("cities1000.txt")
    for i in range(start, start + 40):
        data[i] ^= 0xFF
    (tmp_path / "cities1000.zip").write_bytes(bytes(data))
    with pytest.raises(PlaceListError):
        list(iter_place_files(tmp_path))


def test_bad_bytes_in_a_text_file_are_refused(tmp_path):
    _copy_fixtures(tmp_path)
    (tmp_path / "countryInfo.txt").write_bytes(b"US\tUSA\t840\tUS\t\xff\xfe broken\n")
    with pytest.raises(PlaceListError):
        list(iter_place_files(tmp_path))


def test_a_state_list_that_is_not_one_is_refused(tmp_path):
    """Row 89 review: an HTML admin1 file would label every US town "Everett, US"."""
    _copy_fixtures(tmp_path)
    (tmp_path / "admin1CodesASCII.txt").write_text("<html>Service unavailable</html>\n")
    with pytest.raises(PlaceListError):
        list(iter_place_files(tmp_path))


def test_a_country_list_that_is_too_short_is_refused(tmp_path):
    _copy_fixtures(tmp_path)
    lines = (FIXTURES / "countryInfo.txt").read_text().splitlines()[:10]
    (tmp_path / "countryInfo.txt").write_text("\n".join(lines) + "\n")
    with pytest.raises(PlaceListError):
        list(iter_place_files(tmp_path))
