"""When each person last looked at a diary, for its owner's Sharing page.

`diary_permissions.last_looked_on` is a day in the diary's time zone; NULL is "not yet".
People already in a diary get the day of `entries_seen_at`. Those who joined before that
was kept (row 121, live 2026-12-18) and haven't been seen since get the day they joined,
because accepting an invite opens the diary. Anyone who joined later and was never seen
stays NULL.

The previous release ignores the column, so rolling the app back needs no downgrade.

Revision ID: 0066
Revises: 0052
Create Date: 2026-12-22
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0066"
down_revision = "0052"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("diary_permissions", sa.Column("last_looked_on", sa.Date(), nullable=True))
    # An unknown zone name would stop the migration, so it counts as UTC.
    op.execute(
        """
        UPDATE diary_permissions p
        SET last_looked_on = (
            COALESCE(p.entries_seen_at, p.created_at)
            AT TIME ZONE COALESCE(
                (SELECT z.name FROM pg_timezone_names z WHERE z.name = d.timezone), 'UTC'
            )
        )::date
        FROM diaries d
        WHERE d.id = p.diary_id
          AND (p.entries_seen_at IS NOT NULL OR p.created_at < '2026-12-19T00:00:00Z')
        """
    )


def downgrade() -> None:
    op.drop_column("diary_permissions", "last_looked_on")
