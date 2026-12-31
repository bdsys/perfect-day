"""The backlog's item files: read, write and check (tracker row 171)."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from app.admin.backlog_files import BadItem, Item, parse_item, parse_order, refusal, render_item

ITEM = Item(
    id="160",
    title="Browser protections: step 1 | step 2",
    state="ready",
    waits_on="153",
    due=date(2027, 1, 4),
    size="S",
    prs=(365, 381),
    updated=datetime(2026, 12, 31, 19, 0, 5, tzinfo=UTC),
    body="First | line: <b>bold</b>\n\ntitle: not a field\n\nLast line",
)
GOOD = render_item(ITEM)


def test_round_trip():
    assert parse_item("160", GOOD) == ITEM


def test_round_trip_with_everything_optional_empty():
    bare = Item("AI-3", "Recaps", "idea", "", None, "", (), ITEM.updated, "")
    assert parse_item("AI-3", render_item(bare)) == bare


def test_fields_are_written_in_the_agreed_order():
    names = [line.split(":")[0] for line in GOOD.split("\n\n")[0].splitlines()]
    assert names == ["title", "state", "waits_on", "due", "size", "prs", "updated"]


def test_reads_windows_line_endings_and_minutes():
    text = "title: A\nstate: idea\nupdated: 2026-12-31T19:00Z\n\nOne\nTwo\n".replace("\n", "\r\n")
    item = parse_item("25.4", text)
    assert item.updated == datetime(2026, 12, 31, 19, 0, tzinfo=UTC)
    assert item.body == "One\nTwo"


def _with(field: str, value: str) -> str:
    lines = GOOD.split("\n")
    i = next(n for n, line in enumerate(lines) if line.startswith(f"{field}:"))
    lines[i] = f"{field}: {value}"
    return "\n".join(lines)


@pytest.mark.parametrize(
    ("text", "named"),
    [
        (_with("title", ""), "title"),
        (_with("state", "finished"), "state"),
        (_with("due", "soon"), "due"),
        (_with("waits_on", "somebody"), "waits_on"),
        (_with("size", "XL"), "size"),
        (_with("prs", "abc"), "prs"),
        (_with("updated", "yesterday"), "updated"),
        ("colour: red\n" + GOOD, "colour"),
        ("title: again\n" + GOOD, "title"),
        ("title: A\nstate: idea\nupdated: 2026-12-31T19:00Z\nSome text", "Some text"),
        ("", "title"),
    ],
)
def test_bad_items(text: str, named: str):
    with pytest.raises(BadItem, match=named):
        parse_item("160", text)


def test_a_bad_id_is_refused():
    for bad in ("../order", "160 ", "", "ABC-1", "1.2.3"):
        with pytest.raises(BadItem, match="id"):
            parse_item(bad, GOOD)


def test_order_skips_blanks_and_notes():
    assert parse_order("# The order\r\n161\n\n 153 \nAI-3\n") == ["161", "153", "AI-3"]


@pytest.mark.parametrize(
    "text",
    [
        "write to someone@gmail.com today",
        "the box at 192.168.1.20",
        "10.0.0.4",
        "http://172.16.3.1:8081/",
        # Joined here so that secret scanning doesn't flag this file.
        "ghp" + "_" + "a" * 36,
        "github" + "_pat_" + "a" * 30,
        "sk" + "-ant-" + "a" * 30,
        "AKIA" + "ABCDEFGHIJKLMNOP",
        "glsa" + "_" + "a" * 30,
        "glc" + "_" + "a" * 30,
        "-----" + "BEGIN PRIVATE KEY-----",
    ],
)
def test_private_text_is_refused(text: str):
    assert refusal(text)


def test_a_refusal_does_not_repeat_the_text():
    assert "someone" not in (refusal("someone@gmail.com") or "")


@pytest.mark.parametrize(
    "text",
    [
        "op@example.com",
        "no-reply@perfectday.andrewlass.com",
        "172.40.0.1 and 8.8.8.8",
        "858ee161f0a1b2c3d4e5f60718293a4b5c6d7e8f",
        "the package @types/node",
        "version 10.0.4 of the app",
        "",
    ],
)
def test_ordinary_text_is_allowed(text: str):
    assert refusal(text) is None
