"""Tags (row 148): a friend tagged in an entry, which opens that one entry to them.

Additive: the release before this works on the schema and opens nothing by it.

Revision ID: 0078
Revises: 0077
Create Date: 2026-12-28
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0078"
down_revision = "0077"
branch_labels = None
depends_on = None

_UUID = postgresql.UUID(as_uuid=True)
_TIME = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "entry_tags",
        sa.Column("entry_id", _UUID, sa.ForeignKey("entries.id", ondelete="CASCADE")),
        sa.Column("user_id", _UUID, sa.ForeignKey("users.id", ondelete="CASCADE")),
        sa.Column("tagged_by_user_id", _UUID, sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", _TIME, server_default=sa.func.now(), nullable=False),
        sa.Column("seen_at", _TIME),
        sa.PrimaryKeyConstraint("entry_id", "user_id", name="pk_entry_tags"),
    )
    op.create_index("ix_entry_tags_user_id", "entry_tags", ["user_id"])
    op.create_index("ix_entry_tags_tagged_by", "entry_tags", ["tagged_by_user_id"])
    # For a restored backup (row 141): a tag that was taken off stays off.
    op.execute(
        """
        CREATE TRIGGER trg_entry_tags_taken_back
        AFTER INSERT OR DELETE ON entry_tags FOR EACH ROW WHEN (pg_trigger_depth() = 0)
        EXECUTE FUNCTION taken_back_pair('entry_tag', 'user_id')
        """
    )


def downgrade() -> None:
    op.drop_table("entry_tags")
    op.execute("DELETE FROM taken_back_records WHERE subject = 'entry_tag'")
