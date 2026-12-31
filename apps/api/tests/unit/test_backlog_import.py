"""Moving the tracker and the ideas into item files, once, with nothing lost (row 171)."""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

import pytest

from app.admin.backlog_files import ID_RE, parse_item, parse_order

ROOT = Path(__file__).resolve().parents[4]
TRACKER = (ROOT / "POC_PHASE2_TODO.md").read_text(encoding="utf-8")
IDEAS = (ROOT / "docs" / "BACKLOG.md").read_text(encoding="utf-8")
STATUS = "\n\n**Status so far:** "


@pytest.fixture(scope="module")
def mod():
    spec = importlib.util.spec_from_file_location(
        "backlog_import", ROOT / "scripts" / "backlog_import.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def status_tables(text: str) -> str:
    """The tables whose header ends in Status, by a route of its own: cut at each header."""
    parts = re.split(r"^(?=\| # \|)", text, flags=re.M)[1:]
    return "".join(
        re.split(r"^#", p, flags=re.M)[0]
        for p in parts
        if p.splitlines()[0].rstrip().endswith("| Status |")
    )


def test_every_row_once_and_unchanged(mod):
    items = mod.items_from_tracker(TRACKER)
    ids = re.findall(r"^\| (\d+(?:\.\d+)?) \| ", status_tables(TRACKER), re.M)
    assert [i.id for i in items] == ids
    assert len(ids) == len(set(ids)) >= 166
    for i in items:
        text, status = i.body.rsplit(STATUS, 1)
        assert f"| {i.id} | {text} | {status} |" in TRACKER, i.id


def test_open_rows_have_the_state_that_was_set_by_hand(mod):
    by_id = {i.id: i for i in mod.items_from_tracker(TRACKER)}
    assert set(mod.OPEN) <= set(by_id)
    assert by_id["150"].waits_on == "Andrew"
    assert by_id["153"].waits_on == "161"
    assert str(by_id["44"].due) == "2027-11-16"
    assert by_id["36"].state == "done"


def test_a_row_that_is_not_finished_is_never_called_done(mod):
    """A row added after the states were set by hand must stop the import, not be 'done'."""
    row = "| 999 | **New** (Andrew, 2027-01-01) | Backlog, no design yet |"
    lines = TRACKER.split("\n")
    last = max(n for n, line in enumerate(lines) if line.startswith("| 171 | "))
    lines.insert(last + 1, row)
    with pytest.raises(SystemExit, match="999"):
        mod.items_from_tracker("\n".join(lines))


def test_a_deployed_row_whose_check_is_open_is_live(mod):
    by_id = {i.id: i for i in mod.items_from_tracker(TRACKER)}
    assert {by_id[i].state for i in ("31", "95", "109", "115")} == {"live"}
    assert by_id["109"].waits_on == "Andrew"


def test_a_new_row_whose_check_is_open_stops_the_import(mod):
    row = "| 999 | **New** (Andrew) | **live** 2027-01-01 (PR #999); awaiting Andrew's check |"
    lines = TRACKER.split("\n")
    last = max(n for n, line in enumerate(lines) if line.startswith("| 171 | "))
    lines.insert(last + 1, row)
    with pytest.raises(SystemExit, match="999"):
        mod.items_from_tracker("\n".join(lines))


def test_titles_are_short_and_one_line(mod):
    for i in mod.items_from_tracker(TRACKER) + mod.items_from_ideas(IDEAS):
        assert 0 < len(i.title) <= 90 and "\n" not in i.title and "**" not in i.title, i.id


def test_ideas(mod):
    items = mod.items_from_ideas(IDEAS)
    assert len(items) == 25
    assert {i.state for i in items} == {"idea"}
    ids = {i.id for i in items}
    assert {"AI-1", "P-5", "C-4", "I-5", "X-3"} <= ids
    assert not {"P-1", "P-7"} & ids
    for i in items:
        assert i.body in IDEAS, i.id


def test_output_reads_back(mod, tmp_path):
    mod.main([str(tmp_path)])
    items = {p.stem: p.read_text(encoding="utf-8") for p in (tmp_path / "items").iterdir()}
    for item_id, text in items.items():
        assert ID_RE.match(item_id)
        parse_item(item_id, text)
    order = parse_order((tmp_path / "order.md").read_text(encoding="utf-8"))
    assert order == ["161", "153", "160", "169", "100", "140", "150", "170"]
    assert set(order) <= set(items)
    assert "public" in (tmp_path / "README.md").read_text(encoding="utf-8")
