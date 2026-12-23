"""When each photo was added to its entry, and by whom.

Photos added to an entry the family has already seen are new to them. Existing rows stay
empty, so nothing old looks new on release day. A person's name goes with their account
(SET NULL); the photo stays. The previous release ignores both columns, so rolling the app
back needs no downgrade.

Revision ID: 0056
Revises: 0049
Create Date: 2026-12-22
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0056"
down_revision = "0049"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "entry_photos", sa.Column("added_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "entry_photos",
        sa.Column("added_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_entry_photos_added_by_user_id_users",
        "entry_photos",
        "users",
        ["added_by_user_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_entry_photos_added_by_user_id", "entry_photos", ["added_by_user_id"])


def downgrade() -> None:
    op.drop_index("ix_entry_photos_added_by_user_id", table_name="entry_photos")
    op.drop_constraint("fk_entry_photos_added_by_user_id_users", "entry_photos", type_="foreignkey")
    op.drop_column("entry_photos", "added_by_user_id")
    op.drop_column("entry_photos", "added_at")
