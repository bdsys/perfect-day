"""Row 107: an invitation's street address, for Get Directions.

`parties.place` stays the venue's name; invitations made before keep their one line there
and no address. A new nullable column the previous release never reads: safe to roll back past.

Revision ID: 0034
Revises: 0033
Create Date: 2026-12-14
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("parties", sa.Column("address", sa.String(length=300), nullable=True))


def downgrade() -> None:
    op.drop_column("parties", "address")
