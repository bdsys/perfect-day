"""When each person last looked at a diary, for its owner's Sharing page.

`diary_permissions.last_looked_on` is a day in the diary's time zone; NULL is "not yet".
Looks from before this don't count (the owner's decision, 2026-12-24), so people already in
a diary get `0001-01-01`: the Sharing page says nothing about them until they look again.

The previous release ignores the column, so rolling the app back needs no downgrade.

Revision ID: 0066
Revises: 0059
Create Date: 2026-12-22
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0066"
down_revision = "0059"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("diary_permissions", sa.Column("last_looked_on", sa.Date(), nullable=True))
    op.execute("UPDATE diary_permissions SET last_looked_on = DATE '0001-01-01'")


def downgrade() -> None:
    op.drop_column("diary_permissions", "last_looked_on")
