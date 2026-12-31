"""The CSV files in "Download my data" (row 159)."""

from __future__ import annotations

import csv
import io
import uuid
from datetime import UTC, date, datetime

import pytest

from app.services.export import csv_files, read_me
from app.services.export.choices import Choices
from app.services.export.contents import (
    CommentReactionX,
    CommentX,
    DiaryX,
    EntryX,
    Export,
    OwnCommentX,
    PhotoX,
)
from app.services.viewer_entry import ViewerWeather

AT = datetime(2026, 12, 14, 20, 0, 5, tzinfo=UTC)


def _export(text: str = "Swings") -> Export:
    photo = uuid.uuid4()
    entry = EntryX(
        id=uuid.uuid4(),
        day=date(2026, 12, 14),
        last_day=None,
        title='Zoë, "higher"\nand up',
        text=text,
        status="published",
        made_by="Sam",
        created_at=AT,
        updated_at=AT,
        published_at=AT,
        time_zone=None,
        place=None,
        place_from=None,
        place_far=False,
        lat=-47.5,
        lon=None,
        weather=[
            ViewerWeather(date="2026-12-14", condition="Sunny", temperature_max_c=-3.5),
            ViewerWeather(date="2026-12-15", condition="Rain"),
        ],
        tagged=["Eve", "Pat"],
        photo_ids=[photo],
        events=[],
        reactions=[],
        comments=[
            CommentX(
                id=uuid.uuid4(),
                by="Mary",
                at=AT,
                text=text,
                gif=None,
                mentions=[],
                reply_to=None,
                reactions=[CommentReactionX(by="Eve", kind="love", at=AT)],
            )
        ],
    )
    diary = DiaryX(
        id=uuid.uuid4(),
        name="Nora's Diary",
        about="Nora",
        relation="child",
        birth_date=None,
        voice=None,
        tone="warm",
        time_zone="UTC",
        home=None,
        home_lat=None,
        home_lon=None,
        reads_the_calendar=True,
        reads_it_every_minutes=60,
        cover_photo_id=None,
        created_at=AT,
        people=[],
        rules=[],
        entries=[entry],
        wish_lists=[],
        invitations=[],
    )
    return Export(
        made_at=AT,
        time_zone="UTC",
        account=None,
        diaries=[diary],
        photos=[
            PhotoX(
                id=photo,
                file="a.jpg",
                yours=True,
                type="image/jpeg",
                bytes=1,
                taken_at=AT,
                camera_said=None,
                lat=None,
                lon=None,
                added_at=AT,
            )
        ],
        comments_elsewhere=[
            OwnCommentX(entry_date=date(2026, 1, 1), diary=None, at=AT, text=text, gif=None)
        ],
    )


def _rows(export: Export, name: str) -> list[dict[str, str]]:
    data = {f.name: f.data for f in csv_files.files(export)}[f"csv/{name}.csv"]
    assert data.startswith(b"\xef\xbb\xbf")  # so that Excel reads the accents
    return list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"), newline="")))


def test_the_words_come_back_as_they_were():
    (row,) = _rows(_export('One, "two"\n\nthree'), "entries")
    assert (row["title"], row["text"]) == ('Zoë, "higher"\nand up', 'One, "two"\n\nthree')
    assert row["tagged"] == "Eve; Pat"


@pytest.mark.parametrize("start", ["=1+1", "+1", "-1 day", "@SUM(1)", "\t=1", "\r=1"])
def test_nothing_somebody_typed_runs_as_a_formula(start):
    export = _export(start)
    for name in ("entries", "comments", "comments_elsewhere"):
        assert _rows(export, name)[0]["text"] == "'" + start
    # Our own numbers stay numbers.
    (row,) = _rows(export, "entries")
    assert row["lat"] == "-47.5"
    first, second = _rows(export, "weather")
    assert (first["entry_id"], first["temperature_max_c"]) == (row["id"], "-3.5")
    assert (second["date"], second["condition"]) == ("2026-12-15", "Rain")


def test_the_files_fit_together():
    export = _export()
    (entry,), (comment,) = _rows(export, "entries"), _rows(export, "comments")
    (link,), (photo,) = _rows(export, "entry_photos"), _rows(export, "photos")
    (diary,) = _rows(export, "diaries")
    assert entry["diary_id"] == diary["id"]
    assert comment["entry_id"] == link["entry_id"] == entry["id"]
    assert link["photo_id"] == photo["id"]
    (liked,) = _rows(export, "comment_reactions")
    assert (liked["comment_id"], liked["by"]) == (comment["id"], "Eve")
    assert liked["entry_id"] == entry["id"] and _rows(export, "reactions") == []


def test_every_kind_of_thing_has_a_file():
    """A list or a field added to the export fails here until the CSV has it too."""
    assert csv_files.missing() == set()


def test_read_me_says_what_is_there():
    both = read_me.file(Choices(as_json=True, as_csv=True)).data.decode("utf-8-sig")
    assert "data.json" in both and "csv" in both and "Recently deleted" in both
    only = read_me.file(Choices(as_json=True, as_csv=False)).data.decode("utf-8-sig")
    assert "CSV" not in only
