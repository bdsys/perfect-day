"""Row 116: count Google Photos picks the plan's photo limit left out.

One integer column on photo_imports, 0 for every existing import. The previous release
ignores it, so rolling the app back needs no downgrade.

Revision ID: 0042
Revises: 0041
Create Date: 2026-12-17
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0042"
down_revision = "0041"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "photo_imports",
        sa.Column("over_limit", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_column("photo_imports", "over_limit")
