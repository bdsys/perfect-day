"""GIFs in comments (row 149): the short name of one, at KLIPY.

Additive: the release before this works on the schema, and shows a comment that is only a GIF
without words.

Revision ID: 0080
Revises: 0079
Create Date: 2026-12-28
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0080"
down_revision = "0079"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("entry_comments", sa.Column("gif_slug", sa.Text()))


def downgrade() -> None:
    op.drop_column("entry_comments", "gif_slug")
