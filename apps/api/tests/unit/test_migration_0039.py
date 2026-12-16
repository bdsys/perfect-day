"""Migration 0039 adds the agreement columns with no default and no backfill (row 112).

Accounts from before row 112 must start without an agreement, so every one of them
sees the agreement screen once.
"""

from __future__ import annotations

from pathlib import Path

MIGRATION = Path(__file__).resolve().parents[2] / "alembic" / "versions" / "0039_ai_agreement.py"


def test_0039_adds_nullable_columns_with_no_default_or_backfill():
    text = MIGRATION.read_text()
    assert 'down_revision = "0038"' in text
    assert "ai_agreed_at" in text
    assert "ai_agreement_version" in text
    assert "server_default" not in text
    assert "UPDATE" not in text.upper().replace("UPDATED", "")
    assert "nullable=True" in text
