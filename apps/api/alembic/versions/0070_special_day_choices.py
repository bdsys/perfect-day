"""Which special days a person turned on or off, and which they skipped this time (row 140).

A new table, empty at first: everybody starts from the list in code. The previous release
ignores it, so rolling the app back needs no downgrade.

`diary_id` stays empty for a holiday, which is chosen per person. It is there for the
child's own days (the design's part 2), which are chosen per diary.

Revision ID: 0070
Revises: 0068
Create Date: 2026-12-27
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0070"
down_revision = "0068"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "special_day_choices",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "diary_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("diaries.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("day", sa.Text(), nullable=False),
        sa.Column("is_on", sa.Boolean(), nullable=True),
        sa.Column("skipped_on", sa.Date(), nullable=True),
        # An empty diary counts as equal, so a holiday has one row per person.
        sa.UniqueConstraint(
            "user_id",
            "diary_id",
            "day",
            name="uq_special_day_choices_user_diary_day",
            postgresql_nulls_not_distinct=True,
        ),
        sa.CheckConstraint(
            "is_on IS NOT NULL OR skipped_on IS NOT NULL",
            name="ck_special_day_choices_says_something",
        ),
    )
    op.create_index("ix_special_day_choices_diary_id", "special_day_choices", ["diary_id"])


def downgrade() -> None:
    op.drop_table("special_day_choices")
