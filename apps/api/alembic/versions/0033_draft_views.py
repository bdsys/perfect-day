"""Row 100: new drafts per person.

diary_draft_views holds when each person last opened a diary's Draft list; entries gain
created_by_user_id, the person who made an entry by hand, and ai_requested_by_user_id, who
asked for the AI's latest draft. Both are new and nullable or
separate, so the previous release runs on this schema: safe to roll back past.

Revision ID: 0033
Revises: 0032
Create Date: 2026-12-07
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0033"
down_revision = "0032"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "diary_draft_views",
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "diary_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("diaries.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("seen_at", sa.DateTime(timezone=True), nullable=False),
    )
    # The primary key leads with user_id; deleting a diary looks rows up by diary_id.
    op.create_index("ix_diary_draft_views_diary_id", "diary_draft_views", ["diary_id"])
    op.add_column(
        "entries",
        sa.Column(
            "created_by_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.create_index("ix_entries_created_by_user_id", "entries", ["created_by_user_id"])
    op.add_column(
        "entries",
        sa.Column(
            "ai_requested_by_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.create_index("ix_entries_ai_requested_by_user_id", "entries", ["ai_requested_by_user_id"])


def downgrade() -> None:
    op.drop_index("ix_entries_ai_requested_by_user_id", table_name="entries")
    op.drop_column("entries", "ai_requested_by_user_id")
    op.drop_index("ix_entries_created_by_user_id", table_name="entries")
    op.drop_column("entries", "created_by_user_id")
    op.drop_index("ix_diary_draft_views_diary_id", table_name="diary_draft_views")
    op.drop_table("diary_draft_views")
