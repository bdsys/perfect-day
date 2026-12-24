"""Just for us: a third entry status, `just_us`.

Only the diary's owner and editors see such an entry (app/services/entry_access.py). The
Feed's index covers it too, because it is in an editor's Feed.

Going back turns these entries into drafts, never into published ones: they stay hidden.
**Before rolling the app back** to a release without this feature, run this downgrade:
that release doesn't know the status, and would show such an entry to a viewer who still has
its address.

Revision ID: 0067
Revises: 0052
Create Date: 2026-12-23
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0067"
down_revision = "0052"
branch_labels = None
depends_on = None


def _allow(statuses: str) -> None:
    op.drop_constraint("ck_entries_status", "entries", type_="check")
    op.create_check_constraint("ck_entries_status", "entries", f"status IN ({statuses})")


def _feed_index(where: str) -> None:
    op.drop_index("ix_entries_feed", table_name="entries")
    op.create_index(
        "ix_entries_feed",
        "entries",
        ["diary_id", sa.text("published_at DESC"), sa.text("id DESC")],
        postgresql_where=sa.text(f"{where} AND deleted_at IS NULL"),
    )


def upgrade() -> None:
    _allow("'draft','published','just_us'")
    _feed_index("status IN ('published','just_us')")


def downgrade() -> None:
    op.execute("UPDATE entries SET status = 'draft', published_at = NULL WHERE status = 'just_us'")
    _allow("'draft','published'")
    _feed_index("status = 'published'")
