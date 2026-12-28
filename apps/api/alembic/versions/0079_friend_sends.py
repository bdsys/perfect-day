"""Friends, release 2 (row 147): a wish list or an invitation sent to a friend by name.

Additive: the release before this works on the schema.

Revision ID: 0079
Revises: 0078
Create Date: 2026-12-28
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0079"
down_revision = "0078"
branch_labels = None
depends_on = None

_UUID = postgresql.UUID(as_uuid=True)


def upgrade() -> None:
    op.create_table(
        "friend_sends",
        sa.Column("id", _UUID, primary_key=True),
        sa.Column(
            "from_user_id", _UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column(
            "to_user_id", _UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("wish_list_id", _UUID, sa.ForeignKey("wish_lists.id", ondelete="CASCADE")),
        sa.Column("party_id", _UUID, sa.ForeignKey("parties.id", ondelete="CASCADE")),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "num_nonnulls(wish_list_id, party_id) = 1", name="ck_friend_sends_one_page"
        ),
        sa.UniqueConstraint("to_user_id", "wish_list_id", name="uq_friend_sends_wish_list"),
        sa.UniqueConstraint("to_user_id", "party_id", name="uq_friend_sends_party"),
    )
    op.create_index("ix_friend_sends_from", "friend_sends", ["from_user_id", "to_user_id"])
    op.create_index("ix_friend_sends_wish_list", "friend_sends", ["wish_list_id"])
    op.create_index("ix_friend_sends_party", "friend_sends", ["party_id"])


def downgrade() -> None:
    op.drop_table("friend_sends")
