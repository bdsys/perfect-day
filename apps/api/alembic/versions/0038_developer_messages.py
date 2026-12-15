"""Row 111: families' messages to the developers, read in the admin Mailbox.

Deleted with the account (ON DELETE CASCADE). The previous release ignores the table,
so rolling the app back needs no downgrade.

Revision ID: 0038
Revises: 0037
Create Date: 2026-12-15
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

from alembic import op

revision = "0038"
down_revision = "0037"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "developer_messages",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("callback_email", sa.Text, nullable=False),
        sa.Column("body", sa.Text, nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("done_at", sa.DateTime(timezone=True)),
    )
    op.create_index(
        "ix_developer_messages_done_created", "developer_messages", ["done_at", "created_at"]
    )
    op.create_index(
        "ix_developer_messages_user_created", "developer_messages", ["user_id", "created_at"]
    )


def downgrade() -> None:
    op.drop_table("developer_messages")
