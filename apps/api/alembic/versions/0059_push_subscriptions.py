"""Phone notices: the browsers that get them, and what each person was told per diary.

One new table and two new nullable columns, no data change. The previous release ignores
them, so rolling the app back needs no downgrade.

Revision ID: 0059
Revises: 0067
Create Date: 2026-12-23
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0059"
down_revision = "0067"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "push_subscriptions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("session_family_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("endpoint", sa.Text(), nullable=False, unique=True),
        sa.Column("p256dh", sa.Text(), nullable=False),
        sa.Column("auth", sa.Text(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_index("ix_push_subscriptions_user_id", "push_subscriptions", ["user_id"])
    op.add_column(
        "diary_permissions", sa.Column("entries_notified_at", sa.DateTime(timezone=True))
    )
    op.add_column("diary_permissions", sa.Column("notify_after", sa.DateTime(timezone=True)))


def downgrade() -> None:
    op.drop_column("diary_permissions", "notify_after")
    op.drop_column("diary_permissions", "entries_notified_at")
    op.drop_table("push_subscriptions")
