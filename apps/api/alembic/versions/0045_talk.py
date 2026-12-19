"""Row 122: reactions, comments and the bell.

`entry_reactions` and `entry_comments` hold what people in a diary say about its entries;
both go with the entry, the diary and the writer's account. Nothing is stored per notice:
the bell works them out, and needs only when someone last looked. `users.bell_seen_at` is
when a person last opened the bell, `diaries.talk_seen_at` when the owner last opened the
diary. `users.notify_comments` and `notify_reactions` are the two Profile settings, on by
default.

The previous release ignores all of this, so rolling the app back needs no downgrade.

Revision ID: 0045
Revises: 0044
Create Date: 2026-12-18
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

from alembic import op

revision = "0045"
down_revision = "0044"
branch_labels = None
depends_on = None


def _ref(name: str, target: str, **kwargs) -> sa.Column:
    return sa.Column(
        name,
        UUID(as_uuid=True),
        sa.ForeignKey(target, ondelete="CASCADE"),
        nullable=False,
        **kwargs,
    )


def _now(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def upgrade() -> None:
    op.create_table(
        "entry_reactions",
        _ref("entry_id", "entries.id", primary_key=True),
        _ref("user_id", "users.id", primary_key=True),
        sa.Column("kind", sa.String(5), nullable=False),
        _now("reacted_at"),
        sa.CheckConstraint(
            "kind IN ('like','love','laugh','cry','yay')", name="ck_entry_reactions_kind"
        ),
    )
    op.create_index("ix_entry_reactions_user_id", "entry_reactions", ["user_id"])
    op.create_table(
        "entry_comments",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        _ref("entry_id", "entries.id"),
        _ref("user_id", "users.id"),
        sa.Column("body", sa.Text, nullable=False),
        _now("created_at"),
    )
    op.create_index("ix_entry_comments_entry", "entry_comments", ["entry_id", "created_at", "id"])
    op.create_index("ix_entry_comments_user", "entry_comments", ["user_id", "entry_id"])
    for name in ("notify_comments", "notify_reactions"):
        op.add_column("users", sa.Column(name, sa.Boolean, nullable=False, server_default="true"))
    op.add_column("users", sa.Column("bell_seen_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("diaries", sa.Column("talk_seen_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("diaries", "talk_seen_at")
    for name in ("bell_seen_at", "notify_reactions", "notify_comments"):
        op.drop_column("users", name)
    op.drop_table("entry_comments")
    op.drop_table("entry_reactions")
