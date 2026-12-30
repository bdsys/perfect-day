"""A photo's date can be changed, and its own put back (row 156, step two).

Additive: `taken_at` stays the date everything uses, so the release before this works on it
as it is and rolling the app back needs no downgrade.

Revision ID: 0085
Revises: 0084
Create Date: 2026-12-30
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0085"
down_revision = "0084"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("photos", sa.Column("own_taken_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "photos",
        sa.Column("date_changed", sa.Boolean(), nullable=False, server_default="false"),
    )


def downgrade() -> None:
    # Dates people corrected go with it: put the photos' own back first.
    op.execute("UPDATE photos SET taken_at = own_taken_at WHERE date_changed")
    op.drop_column("photos", "date_changed")
    op.drop_column("photos", "own_taken_at")
