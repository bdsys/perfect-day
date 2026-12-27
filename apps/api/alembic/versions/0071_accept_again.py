"""Ask everyone to accept again when the terms change (row 133).

`users.agreed_change` is the newest change an account accepted; empty until it next
agrees, and app/core/agreement.py then works it out from `ai_agreement_version`.
`agreement_acceptances` keeps every acceptance and goes with the account.

Nothing is filled in here. The previous release ignores both, so rolling the app back needs
no downgrade.

Revision ID: 0071
Revises: 0070
Create Date: 2026-12-27
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0071"
down_revision = "0070"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("agreed_change", sa.Integer(), nullable=True))
    op.create_table(
        "agreement_acceptances",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("change_version", sa.Integer(), nullable=False),
        sa.Column("terms_version", sa.Text(), nullable=True),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_agreement_acceptances_user_id", "agreement_acceptances", ["user_id"])


def downgrade() -> None:
    op.drop_table("agreement_acceptances")
    op.drop_column("users", "agreed_change")
