"""Row 128: diary notifications in the bell, starting with new drafts.

`users.notify_diary` is the Profile switch, on by default. Nothing is stored per notice: the
bell works the lines out from the drafts and row 100's `diary_draft_views`. It now asks for
each draft's latest AI run on most page changes, and llm_generations had no index by entry
(deleting an entry scanned the whole table too). The previous release ignores both.

Revision ID: 0052
Revises: 0049
Create Date: 2026-12-22
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0052"
down_revision = "0049"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("notify_diary", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    )
    op.create_index("ix_llm_generations_entry_id", "llm_generations", ["entry_id"])


def downgrade() -> None:
    op.drop_index("ix_llm_generations_entry_id", table_name="llm_generations")
    op.drop_column("users", "notify_diary")
