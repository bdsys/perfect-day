#!/usr/bin/env python3
"""Moves the tracker and the ideas into backlog items, once (tracker row 171).

    python3 scripts/backlog_import.py FOLDER

Writes items/, order.md and README.md into FOLDER; it never touches git or GitHub. Every text
is copied unchanged. Removed again after the move.
"""

from __future__ import annotations

import re
import sys
from datetime import UTC, date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps" / "api"))

from app.admin.backlog_files import ANDREW, Item, render_item  # noqa: E402

# The rows that aren't finished, sorted by hand with Andrew's order of 2026-12-31:
# id: (state, waits on, due).
OPEN: dict[str, tuple[str, str, date | None]] = {
    **{i: ("building", "", None) for i in ("161", "171")},
    **{i: ("ready", "", None) for i in ("63", "160")},
    "58": ("ready", "", date(2027, 1, 31)),
    "135": ("ready", "", date(2027, 1, 4)),
    **{i: ("design", "", None) for i in ("100", "140", "169")},
    **{i: ("waiting", ANDREW, None) for i in ("39", "45", "75", "83", "96", "137", "139", "150")},
    "103": ("waiting", "39", None),
    "138": ("waiting", "137", None),
    "153": ("waiting", "161", None),
    "35": ("live", "", date(2026, 12, 31)),
    **{i: ("live", "", None) for i in ("31", "127", "129", "132", "156")},
    **{i: ("live", ANDREW, None) for i in ("95", "109", "115", "159")},
    "44": ("idea", "", date(2027, 11, 16)),
    **{
        i: ("idea", "", None)
        for i in ("25.4", "85", "86", "136", "143", "144", "163", "164", "167", "168", "170")
    },
}
# Finished rows whose status starts with other words; read one by one on 2026-12-31.
FINISHED = {"14", "92", "97", "107", "121", "122", "147", "149"}
FINISHED_WORDS = re.compile(r"\W*(?:done|live|deployed|merged|validated)\b", re.I)
CHECKED_WORDS = re.compile(r"\W*(?:done|validated)\b", re.I)
CHECK_OPEN = re.compile(r"awaiting|check (?:is )?open|still owed", re.I)

ORDER = ("161", "153", "160", "169", "100", "140", "150", "170")
BUILT_IDEAS = {"P-1", "P-7"}  # the third built one, the navigation toolbar, has no id

ORDER_TEXT = "# What comes next, one id a line. Change it with scripts/backlog.py move.\n"
README = """# Perfect Day backlog

**This branch is public. No personal details, passwords or addresses.**

One file for each item in `items/`; `order.md` says what comes next. Don't edit the files by
hand: use `python3 scripts/backlog.py` from the `main` branch, which checks and pushes each
change. Never merge this branch into `main`, or `main` into it.
"""


def _title(text: str) -> str:
    bold = re.search(r"\*\*(.+?)\*\*", text, re.S)
    title = bold[1] if bold else re.split(r"(?<=[.!?])\s", text, maxsplit=1)[0]
    title = " ".join(title.replace("**", "").split()).rstrip(".:")
    return title if len(title) <= 90 else title[:89].rsplit(" ", 1)[0] + "…"


def _rows(text: str) -> list[str]:
    """The rows of the tables whose header ends in Status. A row can hold line breaks: it
    ends at the first line that ends in a bar."""
    rows: list[str] = []
    in_table = complete = False
    for line in text.split("\n"):
        if line.startswith("| # |"):
            in_table, complete = line.rstrip().endswith("| Status |"), True
        elif in_table and complete and re.match(r"\| \d+(?:\.\d+)? \| ", line):
            rows.append(line)
            complete = line.rstrip().endswith("|")
        elif in_table and not complete:
            rows[-1] += "\n" + line
            complete = line.rstrip().endswith("|")
        elif not line.startswith("|"):
            in_table = False
    return rows


def items_from_tracker(text: str) -> list[Item]:
    now = datetime.now(UTC).replace(microsecond=0)
    items, unsorted = [], []
    for row in _rows(text):
        item_id, rest = row.removeprefix("| ").split(" | ", 1)
        what, status = rest.rstrip().removesuffix(" |").rsplit(" | ", 1)
        if item_id in OPEN:
            state, waits_on, due = OPEN[item_id]
        else:
            state, waits_on, due = "done", "", None
            finished = FINISHED_WORDS.match(status) and (
                CHECKED_WORDS.match(status) or not CHECK_OPEN.search(status)
            )
            if item_id not in FINISHED and not finished:
                unsorted.append(item_id)
        body = f"{what}\n\n**Status so far:** {status}"
        items.append(Item(item_id, _title(what), state, waits_on, due, "", (), now, body))
    if unsorted:
        raise SystemExit(f"Not finished and not sorted by hand yet: {', '.join(unsorted)}")
    return items


def items_from_ideas(text: str) -> list[Item]:
    now = datetime.now(UTC).replace(microsecond=0)
    items = []
    for m in re.finditer(r"^- (\*\*([A-Z]-\d+|AI-\d+): .+?)(?=\n\n|\n- |\Z)", text, re.M | re.S):
        body, item_id = m[1].rstrip(), m[2]
        if item_id in BUILT_IDEAS:
            continue
        title = _title(body).removeprefix(f"{item_id}: ")
        if item_id == "P-5":
            title = "Tags on entries (search is built; no favorites, by choice)"
        items.append(Item(item_id, title, "idea", "", None, "", (), now, body))
    return items


def main(argv: list[str]) -> None:
    if len(argv) != 1:
        raise SystemExit(__doc__)
    folder = Path(argv[0])
    (folder / "items").mkdir(parents=True)  # stops if it is there: never mixes two moves
    items = items_from_tracker((ROOT / "POC_PHASE2_TODO.md").read_text(encoding="utf-8"))
    items += items_from_ideas((ROOT / "docs" / "BACKLOG.md").read_text(encoding="utf-8"))
    for item in items:
        (folder / "items" / f"{item.id}.md").write_text(render_item(item), encoding="utf-8")
    (folder / "order.md").write_text(ORDER_TEXT + "\n".join(ORDER) + "\n", encoding="utf-8")
    (folder / "README.md").write_text(README, encoding="utf-8")
    print(f"{len(items)} items written to {folder}")


if __name__ == "__main__":
    main(sys.argv[1:])
