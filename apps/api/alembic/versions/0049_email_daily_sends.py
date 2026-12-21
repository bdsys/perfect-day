"""A count of the emails sent each day, kept apart from the outbox.

The daily cap (Resend's free plan allows 100 a day) and the admin panel's "Sent today"
counted sent rows in email_outbox, whose rows are deleted with their account. Mail to
an account deleted later that day stopped counting, though Resend had counted it.
email_daily_sends holds one row per UTC day: the date and a number, no addresses and no
content. Seeded from the outbox's sent rows. The previous release ignores the table, so
rolling the app back needs no downgrade.

Revision ID: 0049
Revises: 0048
Create Date: 2026-12-21
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0049"
down_revision = "0048"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "email_daily_sends",
        sa.Column("day", sa.Date(), primary_key=True),
        sa.Column("sent", sa.Integer(), nullable=False, server_default="0"),
    )
    op.execute(
        """
        INSERT INTO email_daily_sends (day, sent)
        SELECT (sent_at AT TIME ZONE 'UTC')::date, count(*)
        FROM email_outbox
        WHERE status = 'sent' AND sent_at IS NOT NULL
        GROUP BY 1
        """
    )


def downgrade() -> None:
    op.drop_table("email_daily_sends")
