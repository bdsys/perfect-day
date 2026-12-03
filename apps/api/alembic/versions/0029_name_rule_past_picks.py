"""Which past events the name rule may make drafts from.

Adds auto_creation_rules.past_until and past_picks. A diary whose calendar was read before
(it has a calendar cursor or any event) starts with past_until in 1970 and no picks, so
nothing changes for it. The previous release keeps working: it ignores both columns, and
both are nullable.

Revision ID: 0029
Revises: 0028
Create Date: 2026-12-03
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "auto_creation_rules", sa.Column("past_until", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "auto_creation_rules", sa.Column("past_picks", postgresql.JSONB(), nullable=True)
    )
    op.create_check_constraint(
        "ck_auto_creation_rules_past_picks",
        "auto_creation_rules",
        "(past_until IS NULL) = (past_picks IS NULL)",
    )
    op.execute(
        "UPDATE auto_creation_rules r SET past_until = to_timestamp(0), past_picks = '[]'::jsonb "
        "WHERE r.source = 'auto_name' AND ("
        "EXISTS (SELECT 1 FROM scan_jobs s WHERE s.diary_id = r.diary_id "
        "AND s.last_calendar_cursor IS NOT NULL) "
        "OR EXISTS (SELECT 1 FROM events e WHERE e.diary_id = r.diary_id))"
    )


def downgrade() -> None:
    op.drop_constraint("ck_auto_creation_rules_past_picks", "auto_creation_rules", type_="check")
    op.drop_column("auto_creation_rules", "past_picks")
    op.drop_column("auto_creation_rules", "past_until")
