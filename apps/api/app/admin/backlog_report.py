"""What the Backlog page shows and what it flags as stale (tracker row 171).

Shared with scripts/backlog.py, so: standard library only, nothing newer than Python 3.12.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from app.admin.backlog_files import ANDREW, CLOSED, STATES, BadItem, Item, parse_item, parse_order

QUIET_AFTER = timedelta(days=3)
DUE_WITHIN = timedelta(days=7)
STALE_AFTER = timedelta(hours=1)
RECENT = 10

_ID = r"(?:[A-Z]{1,2}-)?\d{1,4}(?:\.\d{1,2})?(?![\w.]*\d)"
_BETWEEN = r"\s*(?:,\s*and\b|,|/|&|\band\b|-|–|\bto\b)\s*"
# Only "rows" starts a list: in "(row 63, 2 fixes)" the 2 isn't a row.
_ROW = re.compile(rf"\b(?i:row)\s+#?({_ID})")
_ROWS = re.compile(rf"\b(?i:rows)\s+(#?{_ID}(?:{_BETWEEN}#?{_ID})*)")
_RANGE = re.compile(r"(?<![\w.-])(\d+)\s*(?:-|–|to\b)\s*#?(\d+)(?![\w.])")
LONGEST_RANGE = 50  # "rows 9 to 2000" is a slip: only its two ends count


@dataclass(frozen=True)
class MergedPr:
    number: int
    title: str
    merged_at: datetime


# GitHub's list of pull requests: what to ask for, and the merged ones in its answer.
PULLS_QUERY = {
    "state": "closed",
    "base": "main",
    "sort": "updated",
    "direction": "desc",
    "per_page": "100",
}


def merged_prs(pulls: object) -> list[MergedPr]:
    if not isinstance(pulls, list):
        raise ValueError("not a list of pull requests")
    return [
        MergedPr(int(p["number"]), str(p["title"]), datetime.fromisoformat(p["merged_at"]))
        for p in pulls
        if p["merged_at"]
    ]


@dataclass(frozen=True)
class Flag:
    item_id: str
    title: str
    reason: str


@dataclass(frozen=True)
class Report:
    fetched_at: datetime | None
    stale: bool
    prs_stale: bool  # then "merged after the last update" may be missing from the flags
    counts: dict[str, int]
    waiting: list[Item]
    flags: list[Flag]
    ordered: list[Item]
    rest: dict[str, list[Item]]
    recent: list[Item]


def rows_named(title: str) -> set[str]:
    """The items a pull request's title names: "(row 166)", "rows 35, 129", "rows 156 to 158"."""
    named = set(_ROW.findall(title))
    for m in _ROWS.finditer(title):
        named |= set(re.findall(_ID, m[1]))
        for first, last in ((int(r[1]), int(r[2])) for r in _RANGE.finditer(m[1])):
            if first < last <= first + LONGEST_RANGE:
                named |= {str(n) for n in range(first, last + 1)}
    return named


def says_no_row(title: str) -> bool:
    return "(no row)" in title.lower()


def sort_key(item_id: str) -> tuple[str, int, int]:
    """Numbers first and in number order, then AI-1, AI-2, … AI-10."""
    prefix, _, number = item_id.rpartition("-")
    whole, _, part = number.partition(".")
    return prefix, int(whole), int(part or 0)


def read_items(files: dict[str, str]) -> tuple[dict[str, Item], list[Flag]]:
    """Every item that can be read, and a flag for each that can't."""
    items: dict[str, Item] = {}
    broken: list[Flag] = []
    for path, text in files.items():
        if not path.startswith("items/"):
            continue
        item_id = path.removeprefix("items/").removesuffix(".md")
        try:
            items[item_id] = parse_item(item_id, text)
        except BadItem as e:
            broken.append(Flag(item_id, "", f"its file can't be read: {e}"))
    return items, broken


def _item_flags(item: Item, prs: Iterable[MergedPr], now: datetime) -> list[str]:
    reasons = [
        f"pull request #{pr.number} was merged after the last update"
        for pr in sorted(prs, key=lambda p: p.merged_at)
        if pr.merged_at > item.updated and item.id in rows_named(pr.title)
    ][-1:]  # the newest one says enough
    quiet = now - item.updated
    if item.state == "building" and quiet >= QUIET_AFTER:
        reasons.append(f"being built, but unchanged for {quiet.days} days")
    if item.due is not None:
        today = now.astimezone(UTC).date()
        if item.due < today:
            reasons.append(f"was due {item.due}")
        elif item.due - today <= DUE_WITHIN:
            reasons.append(f"due {item.due}")
    return reasons


def build_report(
    files: dict[str, str],
    prs: list[MergedPr],
    fetched_at: datetime | None,
    now: datetime,
    prs_fetched_at: datetime | None = None,
) -> Report:
    items, flags = read_items(files)
    broken = {f.item_id for f in flags}
    open_items = [i for i in items.values() if i.state not in CLOSED]
    open_items.sort(key=lambda i: sort_key(i.id))

    order = list(dict.fromkeys(parse_order(files.get("order.md", ""))))
    flags += [
        Flag(item_id, "", "it is in the order but has no file")
        for item_id in order
        if item_id not in items and item_id not in broken
    ]
    for item in open_items:
        flags += [Flag(item.id, item.title, reason) for reason in _item_flags(item, prs, now)]

    ordered = [items[i] for i in order if i in items and items[i].state not in CLOSED]
    in_order = {i.id for i in ordered}
    rest: dict[str, list[Item]] = {}
    for state in STATES:
        found = [i for i in items.values() if i.state == state and i.id not in in_order]
        if found:
            rest[state] = sorted(found, key=lambda i: sort_key(i.id))

    waiting = [i for i in open_items if i.waits_on == ANDREW]
    return Report(
        fetched_at=fetched_at,
        stale=fetched_at is not None and now - fetched_at > STALE_AFTER,
        prs_stale=prs_fetched_at is None or now - prs_fetched_at > STALE_AFTER,
        counts={
            "building": sum(i.state == "building" for i in open_items),
            "waiting": len(waiting),
            "flags": len({f.item_id for f in flags}),
        },
        waiting=waiting,
        flags=flags,
        ordered=ordered,
        rest=rest,
        recent=sorted(items.values(), key=lambda i: i.updated, reverse=True)[:RECENT],
    )
