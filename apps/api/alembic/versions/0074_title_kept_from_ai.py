"""The title the app gave an entry when it gives the child's birth date away (row 140).

"Emma's birthday" or "5 months old" beside the entry's date tells the day the child was born,
which the AI is never sent. The prompt leaves the title out while it is still this one.

One nullable column, empty for every existing entry. The previous release doesn't know it:
after a rollback the AI is sent such a title again when it polishes that entry.

Revision ID: 0074
Revises: 0070
Create Date: 2026-12-27
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0074"
down_revision = "0070"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("entries", sa.Column("title_kept_from_ai", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("entries", "title_kept_from_ai")
