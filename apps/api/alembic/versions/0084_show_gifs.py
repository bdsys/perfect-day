"""GIFs show by themselves (row 158): each person's switch in Profile, on for everybody.

Additive: the release before this ignores it, so rolling the app back needs no downgrade.

Revision ID: 0084
Revises: 0083
Create Date: 2026-12-30
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0084"
down_revision = "0083"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("show_gifs", sa.Boolean(), nullable=False, server_default="true"),
    )


def downgrade() -> None:
    op.drop_column("users", "show_gifs")
