#!/usr/bin/env python3
"""The GitHub check "Row in title" (tracker row 172; .github/workflows/pr-title.yml).

A pull request names the backlog items it is about, like "(row 172)", or says "(no row)".
Otherwise the Backlog page can't tell that an item changed and nobody updated it.
Reads PR_TITLE and PR_AUTHOR. Standard library only.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "apps" / "api"))

from app.admin.backlog_report import rows_named, says_no_row, sort_key  # noqa: E402

# A name, because our formatter writes `except A, B:`, which GitHub's Python 3.12 can't read.
UNREADABLE = (subprocess.SubprocessError, OSError)
ROBOT = "dependabot[bot]"  # row 58 covers its updates; no person can have this name


def problem(title: str, author: str, known: set[str]) -> str | None:
    """Why this title won't do, or None."""
    if author == ROBOT:
        return None
    rows = rows_named(title)
    unknown = sorted(rows - known, key=sort_key)
    if unknown:
        return f"The title names a row that isn't in the backlog: {', '.join(unknown)}."
    if rows or says_no_row(title):
        return None
    return (
        "The title names no backlog row. Add it at the end, like (row 172) or (rows 35, 129), "
        "or (no row) if it belongs to none. The rows: python3 scripts/backlog.py list"
    )


def known_rows() -> set[str]:
    for command in (
        # No --depth: run by hand in a full checkout it would cut that repository's history.
        ["git", "fetch", "--quiet", "--no-tags", "origin", "refs/heads/backlog"],
        ["git", "ls-tree", "--full-tree", "--name-only", "FETCH_HEAD", "items/"],
    ):
        done = subprocess.run(  # noqa: S603
            command, check=True, capture_output=True, text=True, timeout=60
        )
    return {Path(path).stem for path in done.stdout.splitlines()}


def main() -> int:
    found: str | None
    title, author = os.environ.get("PR_TITLE", ""), os.environ.get("PR_AUTHOR", "")
    try:
        found = problem(title, author, set() if author == ROBOT else known_rows())
    except UNREADABLE as e:
        said = str(getattr(e, "stderr", None) or e)
        print("git said:", " ".join(said.split()))
        found = "The backlog branch couldn't be read from GitHub. Run this check again."
    if found:
        print(f"::error title=Row in title::{found}")
        return 1
    rows = ", ".join(sorted(rows_named(title), key=sort_key))
    print(f"The title is fine. Rows: {rows or 'none'}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
