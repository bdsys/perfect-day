"""Row 110: a Google Photos import may belong to no entry (picked on the Photos page).

Only makes photo_imports.entry_id nullable. The previous release never lists an import
without an entry (it lists by entry), and its worker would fail one cleanly, so rolling the
app back past this needs no downgrade. The downgrade deletes library imports (their photos
stay in the library) before restoring NOT NULL.

Revision ID: 0036
Revises: 0035
Create Date: 2026-12-15
"""

from __future__ import annotations

from alembic import op

revision = "0036"
down_revision = "0035"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("photo_imports", "entry_id", nullable=True)


def downgrade() -> None:
    op.execute("DELETE FROM photo_imports WHERE entry_id IS NULL")
    op.alter_column("photo_imports", "entry_id", nullable=False)
