"""Who is mentioned in a comment (row 151).

Additive: the release before this works on the schema and doesn't know of mentions.

Revision ID: 0080
Revises: 0079
Create Date: 2026-12-28
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0080"
down_revision = "0079"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "comment_mentions",
        sa.Column(
            "comment_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("entry_comments.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("name", sa.Text(), nullable=False),
    )
    op.create_index("ix_comment_mentions_user", "comment_mentions", ["user_id"])


def downgrade() -> None:
    op.drop_table("comment_mentions")
