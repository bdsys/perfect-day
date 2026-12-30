"""How the photos in "Download my data" are divided over files (row 159)."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta

import pytest

from app.models import EntryPhoto, Photo
from app.services.export import files
from app.services.export.choices import Choices
from app.services.export.contents import build
from app.services.export.files import Part, overview, photo_files, safe_name, split
from tests.fixtures.factories import make_diary, make_entry, make_entry_photo, make_photo
from tests.integration.talk_helpers import make_family, share

D = date


@pytest.fixture
async def f(db_session):
    return await make_family(db_session)


def test_what_fits_is_one_file_open_at_both_ends():
    assert split([(D(2025, 1, 1), 5), (D(2026, 1, 1), 5)], limit=10) == [("", None, None, 10)]
    assert split([], limit=10) == []


def test_by_year_and_then_in_parts():
    days = [
        (D(2024, 5, 1), 4),
        (D(2025, 1, 1), 6),
        (D(2025, 1, 2), 6),
        (D(2025, 1, 3), 3),
        (D(2026, 2, 1), 20),  # one day over the limit stays whole
        (D(2026, 2, 2), 1),
    ]
    assert split(days, limit=10) == [
        ("2024", None, D(2025, 1, 1), 4),
        ("2025, part 1", D(2025, 1, 1), D(2025, 1, 2), 6),
        ("2025, part 2", D(2025, 1, 2), D(2026, 1, 1), 9),
        ("2026, part 1", D(2026, 1, 1), D(2026, 2, 2), 20),
        ("2026, part 2", D(2026, 2, 2), None, 1),
    ]


def test_no_day_falls_between_two_files():
    days = [(D(2020, 1, 1) + timedelta(days=17 * n), 3 + n % 5) for n in range(200)]
    parts = split(days, limit=25)
    assert parts[0][1] is None and parts[-1][2] is None
    for (_, _, until, _), (_, first, _, _) in zip(parts, parts[1:], strict=False):
        assert until == first
    assert sum(p[3] for p in parts) == sum(n for _, n in days)
    assert len({p[0] for p in parts}) == len(parts)


@pytest.mark.parametrize(
    ("name", "safe"),
    [
        ("Nora's Diary", "Nora's Diary"),
        ('A/B\\C: "D"?', "A B C D"),
        ("🦄 Zoë", "🦄 Zoë"),
        ("x" * 200, "x" * 80),
        ("../..", "Diary"),
        ("\r\n", "Diary"),
    ],
)
def test_a_name_that_every_computer_takes(name, safe):
    assert safe_name(name) == safe


async def _photo(db, user, entry=None, day=D(2026, 3, 1), size=10, **kw) -> Photo:
    at = None if day is None else datetime(day.year, day.month, day.day, 12, tzinfo=UTC)
    photo = await make_photo(db, user=user, taken_at=at, size_bytes=size, **kw)
    if entry is not None:
        await make_entry_photo(db, entry=entry, photo=photo)
    await db.commit()
    return photo


async def _names(db, user, part, drafts=True) -> list[str]:
    return [p.name.removeprefix("photos/") for p in await photo_files(db, user, part, drafts)]


async def test_every_photo_once_and_named_as_in_the_data(db_session, f, monkeypatch):
    monkeypatch.setattr(files, "PART_BYTES", 25)
    other = await make_diary(db_session, f.owner, name="Theo's Diary")
    await share(db_session, f.diary, f.eve, role="editor")
    entries = [
        await make_entry(db_session, d, status=s, entry_date=D(y, m, 1))
        for d, s, y, m in [
            (f.diary, "published", 2025, 3),
            (f.diary, "draft", 2025, 9),
            (f.diary, "just_us", 2026, 2),
            (other, "published", 2026, 4),
        ]
    ]
    for entry in entries:
        for who in (f.owner, f.eve):
            await _photo(db_session, who, entry)
    twice = await _photo(db_session, f.owner, entries[0])
    await make_entry_photo(db_session, entry=entries[3], photo=twice)
    for day in (D(2020, 1, 1), D(2021, 1, 1), D(2022, 1, 1), None):
        await _photo(db_session, f.owner, day=day)
    await db_session.commit()
    for drafts in (True, False):
        o = await overview(db_session, f.owner, drafts)
        assert {d.name for d in o.diaries} == {"Nora's Diary", "Theo's Diary"}
        got: list[str] = []
        for group in [*(d.files for d in o.diaries), o.other.files]:
            in_group = [n for x in group for n in await _names(db_session, f.owner, x.part, drafts)]
            assert len(set(in_group)) == len(in_group)
            got += in_group
        choices = Choices(diary_ids=[d.id for d in o.diaries], drafts=drafts)
        data = await build(db_session, f.owner, choices)
        # Sam's photo of the draft is among the others when drafts are left out.
        assert set(got) == {p.file for p in data.photos}
        assert len(data.photos) == (13 if drafts else 11)
    o = await overview(db_session, f.owner, True)
    nora = next(d for d in o.diaries if d.id == f.diary.id)
    assert (nora.entries, nora.photos) == (4, 7)
    assert [x.name for x in nora.files][0].startswith("Nora's Diary 2025")
    assert all(x.name.endswith(".zip") for x in nora.files)


async def test_what_comes_after_the_page_was_opened_is_in_the_last_file(db_session, f, monkeypatch):
    monkeypatch.setattr(files, "PART_BYTES", 15)
    for m in (3, 6):
        entry = await make_entry(db_session, f.diary, status="published", entry_date=D(2025, m, 1))
        await _photo(db_session, f.owner, entry)
    parts = [x.part for x in (await overview(db_session, f.owner, True)).diaries[0].files]
    assert len(parts) == 2
    late = await make_entry(db_session, f.diary, status="published", entry_date=D(2027, 1, 1))
    between = await make_entry(db_session, f.diary, status="published", entry_date=D(2025, 4, 9))
    ids = {(await _photo(db_session, f.owner, e)).id.hex[:8] for e in (late, between)}
    names = [n for p in parts for n in await _names(db_session, f.owner, p)]
    assert len(names) == 4 and all(any(i in n for n in names) for i in ids)


async def test_nothing_from_a_diary_that_isnt_theirs(db_session, f):
    await _photo(db_session, f.owner, f.entry)
    part = Part(kind="diary", diary_id=f.diary.id)
    assert len(await photo_files(db_session, f.owner, part, True)) == 1
    for who in (f.mary, f.eve):
        assert await photo_files(db_session, who, part, True) == []
        assert (await overview(db_session, who, True)).diaries == []


async def test_somebody_elses_photo_is_a_clean_copy(db_session, f):
    hers = await _photo(db_session, f.mary, f.entry, mime_type="image/heic")
    (p,) = await photo_files(db_session, f.owner, Part(kind="diary", diary_id=f.diary.id), True)
    assert (p.clean, p.user_id, p.mime) == (True, f.mary.id, "image/heic")
    assert p.name == f"photos/{f.entry.entry_date} {hers.id.hex[:8]}.jpg"
    assert p.at.date() == f.entry.entry_date  # the zip has a date for each file too


async def test_a_diary_without_photos_has_no_file(db_session, f):
    o = await overview(db_session, f.owner, True)
    assert [(d.entries, d.photos, d.files) for d in o.diaries] == [(1, 0, [])]
    assert (o.other.photos, o.other.files) == (0, [])
    assert uuid.UUID(str(o.diaries[0].id)) == f.diary.id
    assert await db_session.get(EntryPhoto, (f.entry.id, uuid.uuid4())) is None
