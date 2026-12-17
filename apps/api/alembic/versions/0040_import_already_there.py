"""Row 113: count Google Photos picks that were already on the entry.

One integer column on photo_imports, 0 for every existing import. The previous release
ignores it, so rolling the app back needs no downgrade.

Revision ID: 0040
Revises: 0039
Create Date: 2026-12-16
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0040"
down_revision = "0039"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "photo_imports",
        sa.Column("already_there", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_column("photo_imports", "already_there")
