"""Count Google Photos picks the plan's photo storage left out.

One integer column on photo_imports, 0 for every existing import. The previous release
ignores it, so rolling the app back needs no downgrade.

Revision ID: 0068
Revises: 0059
Create Date: 2026-12-24
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0068"
down_revision = "0059"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "photo_imports",
        sa.Column("over_storage", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_column("photo_imports", "over_storage")
