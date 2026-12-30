"""When a diary's owner last opened each of its entries (row 155): what others said since is
marked on it.

Additive: the release before this works on the schema and doesn't write to the table.

Revision ID: 0082
Revises: 0081
Create Date: 2026-12-29
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0082"
down_revision = "0081"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "entry_talk_views",
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "entry_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("entries.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("seen_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_entry_talk_views_entry_id", "entry_talk_views", ["entry_id"])


def downgrade() -> None:
    op.drop_table("entry_talk_views")
