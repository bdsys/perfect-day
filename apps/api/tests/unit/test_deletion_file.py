"""Row 67: the sealed file of deletions, and which of its records a restore repeats."""

from __future__ import annotations

import io
import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.core.config import get_settings
from app.services.deletion_records import (
    Record,
    Snapshot,
    TakenBack,
    last_states,
    missing_records,
    read_snapshots,
    write_snapshot,
)

NOW = datetime(2026, 12, 27, 11, 0, 0, 123456, tzinfo=UTC)
SECRET = "00112233445566778899aabbccddeeff00112233445566778899aabbccddeeff"  # noqa: S105


@pytest.fixture(autouse=True)
def master_secret(monkeypatch):
    monkeypatch.setenv("MASTER_SECRET", SECRET)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def rec(seq: int, subject_id: uuid.UUID | None = None, *, subject="diary", gone=False, **kw):
    return Record(
        id=uuid.uuid4(),
        seq=seq,
        at=kw.pop("at", NOW),
        subject=subject,
        subject_id=subject_id or uuid.uuid4(),
        gone=gone,
        **kw,
    )


def sealed(records: list[Record], made_at: datetime = NOW) -> bytes:
    out = io.BytesIO()
    assert write_snapshot(
        records, recording_since=NOW - timedelta(days=9), made_at=made_at, out=out
    ) == len(records)
    return out.getvalue()


def read(data: bytes) -> tuple[list[Snapshot], dict[str, str]]:
    return read_snapshots(io.BytesIO(data))


def test_round_trip():
    records = [
        rec(1, deleted_at=NOW, hard_delete_after=NOW, owner_user_id=uuid.uuid4()),
        rec(2, subject="photo", gone=True),
    ]
    good, bad = read(sealed(records))
    assert bad == {}
    assert good == [Snapshot(NOW, NOW - timedelta(days=9), records)]


def test_an_empty_list_is_a_good_file():
    good, bad = read(sealed([]))
    assert [s.records for s in good] == [[]] and bad == {}


def small(seq: int, subject="comment", state="gone") -> TakenBack:
    return TakenBack(uuid.uuid4(), seq, NOW, subject, uuid.uuid4(), state)


def test_small_things_travel_in_the_first_line():
    """Row 141. A release from before them reads the other lines and doesn't look there."""
    records, taken = [rec(1)], [small(1), small(2, "from_a_later_release", "something")]
    out = io.BytesIO()
    since = NOW - timedelta(days=2)
    n = write_snapshot(
        records,
        recording_since=NOW - timedelta(days=9),
        made_at=NOW,
        out=out,
        taken_back=taken,
        taken_back_since=since,
    )
    assert n == 3
    good, bad = read(out.getvalue())
    assert bad == {}
    assert good == [Snapshot(NOW, NOW - timedelta(days=9), records, since, taken)]
    head, *lines = [json.loads(line) for line in out.getvalue().splitlines()]
    assert head["v"] == 1 and len(lines) == 2 and lines[-1]["records"] == 1


def test_a_file_from_before_small_things_is_a_good_file():
    (one,), bad = read(sealed([rec(1)]))
    assert bad == {} and one.taken_back == [] and one.taken_back_since is None


def test_a_changed_small_thing_is_refused():
    out = io.BytesIO()
    write_snapshot(
        [],
        recording_since=NOW,
        made_at=NOW,
        out=out,
        taken_back=[small(1)],
        taken_back_since=NOW,
    )
    good, bad = read(out.getvalue().replace(b"comment", b"message"))
    assert good == [] and bad == {"stdin": "its seal does not match"}


def test_nothing_at_all_is_no_file():
    assert read(b"") == ([], {})


def test_cut_off_anywhere_is_refused():
    whole = sealed([rec(1), rec(2), rec(3)])
    ends = [i for i, byte in enumerate(whole) if byte == 10]
    for end in [10, *(e + 1 for e in ends[:-1]), len(whole) - 5]:
        good, bad = read(whole[:end])
        assert good == [] and list(bad) == ["stdin"], end


@pytest.mark.parametrize("line", [0, 1, 2])
def test_a_changed_line_is_refused(line):
    lines = sealed([rec(1), rec(2)]).splitlines(keepends=True)
    value = json.loads(lines[line])
    value["made_at" if line == 0 else "at"] = "2027-01-01T00:00:00+00:00"
    lines[line] = json.dumps(value, separators=(",", ":")).encode() + b"\n"
    good, bad = read(b"".join(lines))
    assert good == [] and bad == {"stdin": "its seal does not match"}


def test_a_record_taken_out_with_the_number_put_right_is_refused():
    lines = sealed([rec(1), rec(2)]).splitlines(keepends=True)
    end = json.loads(lines[-1])
    end["records"] = 1
    good, bad = read(lines[0] + lines[1] + json.dumps(end).encode() + b"\n")
    assert good == [] and "stdin" in bad


def test_another_master_secret_is_refused(monkeypatch):
    data = sealed([rec(1)])
    monkeypatch.setenv("MASTER_SECRET", "ff" * 32)
    get_settings.cache_clear()
    assert read(data) == ([], {"stdin": "its seal does not match"})


def test_another_version_is_refused(monkeypatch):
    monkeypatch.setattr("app.services.deletion_records.VERSION", 2)
    data = sealed([rec(1)])
    monkeypatch.undo()
    monkeypatch.setenv("MASTER_SECRET", SECRET)
    get_settings.cache_clear()
    assert read(data) == ([], {"stdin": "written by another version of the app"})


def test_a_bad_file_between_good_ones_is_named_and_the_others_are_used():
    one, two = rec(1), rec(2)
    data = b"\n#file a\n" + sealed([one])
    data += b"\n#file broken\n" + sealed([one, two])[:-30]
    data += b"\n#file nothing\n"
    data += b"\n#file b\n" + sealed([one, two])
    good, bad = read(data)
    assert [len(s.records) for s in good] == [1, 2]
    assert set(bad) == {"broken", "nothing"}


def test_a_refusal_never_says_what_is_in_the_file():
    record = rec(1)
    _, bad = read(sealed([record])[:-20])
    assert str(record.subject_id) not in str(bad)


# --- which records, and which state wins -------------------------------------------


def test_only_what_the_night_lacks_once_each_and_in_order():
    night, a, b = rec(1), rec(2), rec(3)
    found = missing_records([b, a, night, a, b], {night.id})
    assert found == [a, b]


def test_nothing_missing():
    a = rec(1)
    assert missing_records([a], {a.id}) == [] and last_states([]) == {}


def test_deleted_taken_back_and_deleted_again_is_deleted():
    who = uuid.uuid4()
    states = last_states(
        [
            rec(3, who, subject="account", deleted_at=NOW),
            rec(1, who, subject="account", deleted_at=NOW),
            rec(2, who, subject="account"),
        ]
    )
    assert states["account", who].deleted_at == NOW


def test_a_to_b_to_c_goes_to_c():
    diary, b, c = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    states = last_states([rec(1, diary, owner_user_id=b), rec(2, diary, owner_user_id=c)])
    assert states["diary", diary].owner_user_id == c


def test_the_counter_decides_when_the_clock_ran_backwards():
    diary = uuid.uuid4()
    first = rec(1, diary, at=NOW + timedelta(hours=5), deleted_at=NOW)
    second = rec(2, diary, at=NOW)
    assert last_states([second, first])["diary", diary] is second


def test_a_diary_and_an_entry_with_one_id_are_two_subjects():
    same = uuid.uuid4()
    assert len(last_states([rec(1, same), rec(2, same, subject="entry")])) == 2
