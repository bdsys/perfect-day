"""Row 169: entries that share themselves, set per rule.

entry_self_shares holds a draft's clock and whether somebody stopped it. Additive: the release
before doesn't read it, so rolling the app back needs no downgrade; nothing shares itself then.
Once this release is back, a clock that ran out meanwhile gets a new 24 hours (TOO_LATE in
services/self_share.py), also on an entry that was unpublished on the old release.

Revision ID: 0089
Revises: 0088
Create Date: 2027-01-01
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0089"
down_revision = "0088"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "entry_self_shares",
        sa.Column(
            "entry_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("entries.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("version", sa.Text()),
        sa.Column("shares_at", sa.DateTime(timezone=True)),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("stopped_at", sa.DateTime(timezone=True)),
        sa.Column(
            "stopped_by_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
        ),
        sa.Column("shared_at", sa.DateTime(timezone=True)),
        sa.Column("shared_with", sa.Integer()),
    )
    op.create_index(
        "ix_entry_self_shares_stopped_by_user_id", "entry_self_shares", ["stopped_by_user_id"]
    )
    op.create_index(
        "ix_entry_self_shares_running",
        "entry_self_shares",
        ["shares_at"],
        postgresql_where=sa.text("shares_at IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_table("entry_self_shares")
