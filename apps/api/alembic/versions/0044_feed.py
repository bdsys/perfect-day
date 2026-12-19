"""Row 121: the Feed.

`diary_permissions.entries_seen_at` is when a member last saw the diary's entries, and
`entries.published_by_user_id` who published an entry, so nobody's own entry counts as new
to them. Both are NULL for existing rows: a member then gets the last 7 days as new. The
index serves the Feed, which reads published entries by publish time.

The previous release ignores all three, so rolling the app back needs no downgrade.

Revision ID: 0044
Revises: 0043
Create Date: 2026-12-18
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

from alembic import op

revision = "0044"
down_revision = "0043"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "diary_permissions",
        sa.Column("entries_seen_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "entries", sa.Column("published_by_user_id", UUID(as_uuid=True), nullable=True)
    )
    op.create_foreign_key(
        "fk_entries_published_by_user_id_users",
        "entries",
        "users",
        ["published_by_user_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_entries_published_by_user_id", "entries", ["published_by_user_id"])
    op.create_index(
        "ix_entries_feed",
        "entries",
        ["diary_id", sa.text("published_at DESC"), sa.text("id DESC")],
        postgresql_where=sa.text("status = 'published' AND deleted_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_entries_feed", table_name="entries")
    op.drop_index("ix_entries_published_by_user_id", table_name="entries")
    op.drop_constraint("fk_entries_published_by_user_id_users", "entries", type_="foreignkey")
    op.drop_column("entries", "published_by_user_id")
    op.drop_column("diary_permissions", "entries_seen_at")
