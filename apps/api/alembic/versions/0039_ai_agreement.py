"""Row 112: each account's agreement to the AI.

Two nullable columns on users, with no backfill: accounts from before row 112 have not
agreed, so each sees the agreement once. The previous release ignores the columns, so
rolling the app back needs no downgrade.

Revision ID: 0039
Revises: 0038
Create Date: 2026-12-16
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0039"
down_revision = "0038"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("ai_agreed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("users", sa.Column("ai_agreement_version", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "ai_agreement_version")
    op.drop_column("users", "ai_agreed_at")
