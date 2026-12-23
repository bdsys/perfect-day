"""Deleted photos and entries in the trash are erased after 30 days.

- `admin_status` key `trash_erasing_since`: when this release arrived. Nothing is erased in
  the 30 days after it, so whatever was deleted before gets a full 30 days too: nobody had
  been told it would go. The rows themselves are not touched: `deleted_at` stays the one
  date the job goes by.
- `erased_happenings`: one-way fingerprints of the calendar events that were on an erased
  entry, so a later scan or backfill doesn't write the entry again. No text, no dates.

The previous release ignores both, so rolling the app back needs no downgrade. (Its worker
doesn't have the job, so nothing is erased while it runs.)

Revision ID: 0063
Revises: 0049
Create Date: 2026-12-22
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0063"
down_revision = "0049"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "erased_happenings",
        sa.Column(
            "diary_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("diaries.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("fingerprint", sa.Text(), primary_key=True),
    )
    op.execute(
        """
        INSERT INTO admin_status (key, value, updated_at)
        VALUES ('trash_erasing_since', jsonb_build_object('since', now()), now())
        ON CONFLICT (key) DO NOTHING
        """
    )


def downgrade() -> None:
    op.execute("DELETE FROM admin_status WHERE key = 'trash_erasing_since'")
    op.drop_table("erased_happenings")
