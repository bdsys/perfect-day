"""Row 123: the sender's IP, country and browser, saved with a message to the developers.

Three nullable text columns on developer_messages. Messages sent before this keep NULL,
shown as "not recorded" in the admin Mailbox. The previous release ignores the columns,
so rolling the app back needs no downgrade.

Revision ID: 0046
Revises: 0045
Create Date: 2026-12-19
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0046"
down_revision = "0045"
branch_labels = None
depends_on = None

COLUMNS = ("sender_ip", "sender_country", "sender_browser")


def upgrade() -> None:
    for name in COLUMNS:
        op.add_column("developer_messages", sa.Column(name, sa.Text(), nullable=True))


def downgrade() -> None:
    for name in reversed(COLUMNS):
        op.drop_column("developer_messages", name)
