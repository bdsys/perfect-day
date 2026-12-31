"""What the Backlog page shows, and what it flags (tracker row 171)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from app.admin.backlog_files import Item, render_item
from app.admin.backlog_report import MergedPr, build_report

NOW = datetime(2026, 12, 31, 20, 0, tzinfo=UTC)
FRESH = NOW - timedelta(minutes=3)


def item(item_id: str, state: str = "ready", **kw) -> Item:
    values = {
        "title": f"Item {item_id}",
        "waits_on": "",
        "due": None,
        "size": "",
        "prs": (),
        "updated": NOW - timedelta(hours=1),
        "body": "Text",
        **kw,
    }
    return Item(id=item_id, state=state, **values)


def files(*items: Item, order: str = "") -> dict[str, str]:
    out = {f"items/{i.id}.md": render_item(i) for i in items}
    out["order.md"] = order
    return out


def report(*items: Item, order: str = "", prs: list[MergedPr] | None = None):
    return build_report(files(*items, order=order), prs or [], FRESH, NOW)


def flagged(r) -> dict[str, str]:
    return {f.item_id: f.reason for f in r.flags}


def test_flags_merged_pr_after_update():
    updated = datetime(2026, 12, 31, 19, 0, tzinfo=UTC)
    second = timedelta(seconds=1)
    r = report(
        item("1", updated=updated),
        item("2", updated=updated),
        item("3", "done", updated=updated),
        item("4", "dropped", updated=updated),
        item("5", updated=updated),
        prs=[
            MergedPr(381, "After (row 1)", updated + second),
            MergedPr(382, "Before (row 2)", updated - second),
            MergedPr(383, "Closed ones (rows 3, 4)", updated + second),
            MergedPr(384, "Not an item (row 99)", updated + second),
        ],
    )
    assert set(flagged(r)) == {"1"}
    assert "#381" in flagged(r)["1"]


def test_one_pull_request_can_flag_several_items():
    updated = NOW - timedelta(hours=2)
    r = report(
        item("35", updated=updated),
        item("129", updated=updated),
        prs=[MergedPr(270, "Both (rows 35, 129)", NOW - timedelta(hours=1))],
    )
    assert set(flagged(r)) == {"35", "129"}


def test_flags_quiet_building():
    three = timedelta(days=3)
    r = report(
        item("1", "building", updated=NOW - three),
        item("2", "building", updated=NOW - three + timedelta(seconds=1)),
        item("3", "ready", updated=NOW - three * 10),
    )
    assert set(flagged(r)) == {"1"}
    assert "3 days" in flagged(r)["1"]


def test_flags_due():
    r = report(
        item("1", due=date(2027, 1, 7)),
        item("2", due=date(2027, 1, 8)),
        item("3", due=date(2026, 12, 30)),
        item("4", "done", due=date(2026, 12, 30)),
        item("5", due=date(2026, 12, 31)),
    )
    assert flagged(r) == {
        "1": "due 2027-01-07",
        "3": "was due 2026-12-30",
        "5": "due 2026-12-31",
    }


def test_two_reasons_are_two_flags_but_one_item_in_the_count():
    r = report(item("1", "building", updated=NOW - timedelta(days=4), due=date(2026, 12, 30)))
    assert len(r.flags) == 2
    assert r.counts["flags"] == 1


def test_broken_file_is_flagged_not_lost():
    given = files(item("1"), order="998\n1\n2\n")
    given["items/2.md"] = "title: x\nstate: nonsense\n\n"
    given["items/we ird.md"] = render_item(item("3"))
    r = build_report(given, [], FRESH, NOW)
    assert set(flagged(r)) == {"998", "2", "we ird"}
    assert "state" in flagged(r)["2"]
    assert [i.id for i in r.ordered] == ["1"]


def test_waiting_is_only_andrew():
    r = report(
        item("1", "waiting", waits_on="Andrew"),
        item("2", "waiting", waits_on="137"),
        item("3", "live", waits_on="Andrew"),
        item("4", "done", waits_on="Andrew"),
    )
    assert [i.id for i in r.waiting] == ["1", "3"]
    assert r.counts["waiting"] == 2


def test_order_rest_and_counts():
    r = report(
        item("10"),
        item("9"),
        item("2", "building"),
        item("AI-3", "idea"),
        item("5", "done"),
        order="2\n10\n5\n2\n",
    )
    assert [i.id for i in r.ordered] == ["2", "10"]  # closed ones and repeats left out
    assert {s: [i.id for i in v] for s, v in r.rest.items()} == {
        "ready": ["9"],
        "idea": ["AI-3"],
        "done": ["5"],
    }
    assert r.counts == {"building": 1, "waiting": 0, "flags": 0}


def test_rest_is_sorted_by_number():
    r = report(*(item(i, "idea") for i in ("100", "25.4", "9", "AI-3", "25", "AI-10")))
    assert [i.id for i in r.rest["idea"]] == ["9", "25", "25.4", "100", "AI-3", "AI-10"]


def test_recent_is_the_ten_updated_last():
    r = report(*(item(str(n), updated=NOW - timedelta(hours=n)) for n in range(1, 13)))
    assert [i.id for i in r.recent] == [str(n) for n in range(1, 11)]


@pytest.mark.parametrize(("minutes", "stale"), [(59, False), (60, False), (61, True)])
def test_stale_after_an_hour(minutes: int, stale: bool):
    assert build_report({}, [], NOW - timedelta(minutes=minutes), NOW).stale is stale


def test_no_copy_yet():
    r = build_report({}, [], None, NOW)
    assert (r.fetched_at, r.flags, r.ordered, r.rest) == (None, [], [], {})
    assert r.counts == {"building": 0, "waiting": 0, "flags": 0}


@pytest.mark.parametrize(
    ("age", "stale"), [(timedelta(minutes=60), False), (timedelta(minutes=61), True), (None, True)]
)
def test_an_old_copy_of_the_pull_requests_is_stale_too(age: timedelta | None, stale: bool):
    r = build_report({}, [], FRESH, NOW, prs_fetched_at=NOW - age if age is not None else None)
    assert (r.stale, r.prs_stale) == (False, stale)
