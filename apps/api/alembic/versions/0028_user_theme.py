"""users.theme: match the device, light or dark.

The previous release keeps working: the column has a default and nothing old reads it.

Revision ID: 0028
Revises: 0027
Create Date: 2026-12-03
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("theme", sa.String(6), nullable=False, server_default="system"),
    )
    op.create_check_constraint("ck_users_theme", "users", "theme IN ('system','light','dark')")


def downgrade() -> None:
    op.drop_constraint("ck_users_theme", "users", type_="check")
    op.drop_column("users", "theme")
