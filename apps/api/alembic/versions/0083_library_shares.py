"""Photos can be sent to a friend from the library (row 156): such a share is of no diary.

The release before this works on the schema: it only makes shares with a diary, and finds
these by who sent them or who has them.

Revision ID: 0083
Revises: 0082
Create Date: 2026-12-29
"""

from __future__ import annotations

from alembic import op

revision = "0083"
down_revision = "0082"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("photo_shares", "diary_id", nullable=True)


def downgrade() -> None:
    # The photos themselves are the friend's own copies, and stay.
    op.execute("DELETE FROM photo_shares WHERE diary_id IS NULL")
    op.alter_column("photo_shares", "diary_id", nullable=False)
