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
UNTOUCHED_AFTER = timedelta(days=30)
NOT_LIVE = frozenset({"idea", "ready", "design", "building", "waiting"})
GOES_STALE = frozenset({"ready", "design", "waiting", "live"})
RECENT = 10

_ID = r"(?:[A-Z]{1,2}-)?\d{1,4}(?:\.\d{1,2})?(?![\w.]*\d)"
_BETWEEN = r"\s*(?:,\s*and\b|,|/|&|\+|\band\b|-|–|\bto\b|\bthrough\b)\s*"
# After "row" a list counts only when it ends there, like "(row 160, 161)": in
# "(row 63, 2 fixes)" the 2 isn't a row.
_ROW = re.compile(rf"\b(?i:row)\s+#?({_ID})")
_ROWS = re.compile(rf"\b(?i:rows)\s+(#?{_ID}(?:{_BETWEEN}#?{_ID})*)")
_ROW_LIST = re.compile(rf"\b(?i:row)\s+(#?{_ID}(?:{_BETWEEN}#?{_ID})+)(?=\s*(?:\)|$))")
_RANGE = re.compile(r"(?<![\w.-])(\d+)\s*(?:-|–|to\b|through\b)\s*#?(\d+)(?![\w.])")
LONGEST_RANGE = 50  # "rows 9 to 2000" is a slip: only its two ends count


@dataclass(frozen=True)
class MergedPr:
    number: int
    title: str
    merged_at: datetime
    sha: str = ""  # its commit on main; empty in a copy stored by release 1


@dataclass(frozen=True)
class Deploy:
    commit: str
    at: datetime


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
        MergedPr(
            int(p["number"]),
            str(p["title"]),
            datetime.fromisoformat(p["merged_at"]),
            str(p.get("merge_commit_sha") or ""),
        )
        for p in pulls
        if p["merged_at"]
    ]


def went_live(
    prs: list[MergedPr], deploy: Deploy | None, before: dict[int, datetime]
) -> dict[int, datetime] | None:
    """When each pull request first ran on the live site, by number; `before` is the last
    answer. None when it can't be told: the deploy failed, or its commit isn't in the list."""
    running = next((p for p in prs if deploy and deploy.commit and p.sha == deploy.commit), None)
    if running is None or deploy is None:
        return None
    # Newer than everything remembered: it came with this deploy. The first time nothing is
    # remembered, and only the deployed one surely did.
    known_until = max((p.merged_at for p in prs if p.number in before), default=None)
    live = {}
    for p in prs:
        if p.merged_at <= running.merged_at:
            new = p is running or (known_until is not None and p.merged_at > known_until)
            live[p.number] = before.get(p.number, deploy.at if new else p.merged_at)
    return live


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
    live_known: bool  # else "went live after the last update" can't be told
    counts: dict[str, int]
    waiting: list[Item]
    flags: list[Flag]
    ordered: list[Item]
    rest: dict[str, list[Item]]
    recent: list[Item]
    untouched: list[Item]  # for 30 days, oldest first; not among the flags
    no_row: list[MergedPr]  # of the last 30 days, newest first


def rows_named(title: str) -> set[str]:
    """The items a pull request's title names: "(row 166)", "rows 35, 129", "rows 156 to 158"."""
    named = set(_ROW.findall(title))
    for m in [*_ROWS.finditer(title), *_ROW_LIST.finditer(title)]:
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


def _pr_flag(item: Item, prs: Iterable[MergedPr], live: dict[int, datetime]) -> str | None:
    """The newest pull request that the item doesn't know of: gone live, or else merged."""
    newest_first = sorted(prs, key=lambda p: p.merged_at, reverse=True)
    if item.state in NOT_LIVE:
        for pr in newest_first:
            named = pr.number in item.prs or item.id in rows_named(pr.title)
            if named and pr.number in live and live[pr.number] > item.updated:
                return f"pull request #{pr.number} went live after the last update"
    for pr in newest_first:
        if pr.merged_at > item.updated and item.id in rows_named(pr.title):
            return f"pull request #{pr.number} was merged after the last update"
    return None


def _item_flags(
    item: Item, prs: Iterable[MergedPr], live: dict[int, datetime], now: datetime
) -> list[str]:
    pr_flag = _pr_flag(item, prs, live)
    reasons = [pr_flag] if pr_flag else []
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


def _is_untouched(item: Item, now: datetime) -> bool:
    if item.state not in GOES_STALE or now - item.updated < UNTOUCHED_AFTER:
        return False
    # A date still ahead: somebody decided when to look.
    return item.due is None or item.due < now.astimezone(UTC).date()


def build_report(
    files: dict[str, str],
    prs: list[MergedPr],
    fetched_at: datetime | None,
    now: datetime,
    prs_fetched_at: datetime | None = None,
    live: dict[int, datetime] | None = None,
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
        flags += [
            Flag(item.id, item.title, reason) for reason in _item_flags(item, prs, live or {}, now)
        ]

    ordered = [items[i] for i in order if i in items and items[i].state not in CLOSED]
    in_order = {i.id for i in ordered}
    rest: dict[str, list[Item]] = {}
    for state in STATES:
        found = [i for i in items.values() if i.state == state and i.id not in in_order]
        if found:
            rest[state] = sorted(found, key=lambda i: sort_key(i.id))

    untouched = [i for i in open_items if _is_untouched(i, now)]
    untouched.sort(key=lambda i: i.updated)
    no_row = [
        p
        for p in prs
        if says_no_row(p.title) and not rows_named(p.title) and now - p.merged_at < UNTOUCHED_AFTER
    ]
    waiting = [i for i in open_items if i.waits_on == ANDREW]
    return Report(
        fetched_at=fetched_at,
        stale=fetched_at is not None and now - fetched_at > STALE_AFTER,
        prs_stale=prs_fetched_at is None or now - prs_fetched_at > STALE_AFTER,
        live_known=live is not None,
        counts={
            "building": sum(i.state == "building" for i in open_items),
            "waiting": len(waiting),
            "flags": len({f.item_id for f in flags}),
            "untouched": len(untouched),
        },
        waiting=waiting,
        flags=flags,
        ordered=ordered,
        rest=rest,
        recent=sorted(items.values(), key=lambda i: i.updated, reverse=True)[:RECENT],
        untouched=untouched,
        no_row=sorted(no_row, key=lambda p: p.merged_at, reverse=True),
    )
