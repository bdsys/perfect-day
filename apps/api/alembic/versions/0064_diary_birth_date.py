"""The child's birth date, optional, one per diary.

Entries show how old the child was that day. Only the diary's owner is ever sent the date.
Empty for every existing diary. The previous release ignores the column, so rolling the
app back needs no downgrade (a downgrade deletes the dates).

Revision ID: 0064
Revises: 0052
Create Date: 2026-12-23
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0064"
down_revision = "0052"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("diaries", sa.Column("birth_date", sa.Date(), nullable=True))


def downgrade() -> None:
    op.drop_column("diaries", "birth_date")
