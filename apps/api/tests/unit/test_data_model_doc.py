"""design/02-data-model.md names every table and column there is, and no table that isn't.

It fell behind over 20 migrations. A new table needs a `### ` heading with its name (one
heading may name several that belong together); a new column, a line in that section.
"""

from __future__ import annotations

import pathlib
import re

from app.models import Base

DOC = pathlib.Path(__file__).resolve().parents[4] / "design" / "02-data-model.md"
# Said once at the top, for every table.
EVERYWHERE = {"id", "created_at", "updated_at"}


def _sections() -> dict[str, str]:
    """Table name -> the text under the heading that names it."""
    text = DOC.read_text(encoding="utf-8")
    found = {}
    for heading, body in re.findall(r"^### (.*)\n((?:(?!#{2,3} ).*\n?)*)", text, re.MULTILINE):
        for table in re.findall(r"`(\w+)`", heading):
            found[table] = body
    return found


def test_it_has_every_table_and_no_other():
    assert set(_sections()) == set(Base.metadata.tables)


def test_it_names_every_column():
    sections = _sections()
    missing = []
    for table in Base.metadata.tables.values():
        words = set(re.findall(r"\w+", " ".join(re.findall(r"`[^`\n]*`", sections[table.name]))))
        missing += [f"{table.name}.{c.name}" for c in table.columns
                    if c.name not in words | EVERYWHERE]  # fmt: skip
    assert missing == []
