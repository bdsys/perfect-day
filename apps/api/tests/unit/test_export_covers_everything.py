"""Everything we keep is either in "Download my data" or left out for a reason (row 159).

A new table or column fails here until somebody decides. `IN` is what
app/services/export/contents.py writes; the design says why the rest stays out:
docs/superpowers/specs/2026-12-30-data-export-design.md § What is in it.
"""

from __future__ import annotations

from app.models import Base
from app.services.export.coverage import IN, OUT, OUT_COLUMNS


def test_every_table_is_decided():
    tables = set(Base.metadata.tables)
    assert set(IN) | set(OUT) == tables
    assert not set(IN) & set(OUT)


def test_every_column_is_decided():
    for name, columns in IN.items():
        out = set(OUT_COLUMNS.get(name, {}))
        assert not columns & out, name
        assert columns | out == set(Base.metadata.tables[name].columns.keys()), name
    assert set(OUT_COLUMNS) <= set(IN)
