"""Row 94: keep past profile pictures.

`user_avatars` lists every picture a person uploaded and keeps (up to 5). The one in use
is still named by `users.avatar_s3_key` / `avatar_dek_ciphertext`, so the release before
row 94 runs unchanged on this schema and a rollback needs no downgrade.

Upgrade copies each user's picture in use in as their first kept picture. Downgrade drops
the table; it can't reach storage, so the objects of kept pictures not in use stay until
account hard delete scrubs `{user_id}/`.

Revision ID: 0043
Revises: 0042
Create Date: 2026-12-17
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

from alembic import op

revision = "0043"
down_revision = "0042"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "user_avatars",
        sa.Column(
            "id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")
        ),
        sa.Column(
            "user_id",
            UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("s3_key", sa.Text(), nullable=False, unique=True),
        sa.Column("dek_ciphertext", sa.LargeBinary(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        # Set when storage says the file is gone: hidden while set, deleted after 7 days.
        sa.Column("missing_since", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_user_avatars_user_created", "user_avatars", ["user_id", "created_at"])
    op.execute(
        "INSERT INTO user_avatars (user_id, s3_key, dek_ciphertext) "
        "SELECT id, avatar_s3_key, avatar_dek_ciphertext FROM users "
        "WHERE avatar_s3_key IS NOT NULL AND avatar_dek_ciphertext IS NOT NULL"
    )


def downgrade() -> None:
    op.drop_index("ix_user_avatars_user_created", table_name="user_avatars")
    op.drop_table("user_avatars")
