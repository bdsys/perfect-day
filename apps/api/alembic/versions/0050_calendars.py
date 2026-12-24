"""Which calendars a diary reads, each with its own sync token and events (rows 56 and 76).

events.calendar_id says which of the owner's Google calendars a copy came from
('primary' is Google's own name for a person's main calendar), and joins the key, so the
same meeting in two calendars is two rows that never overwrite each other. Existing events
came from the main calendar: production has read no other.

diary_calendar_filters.sync_token is that calendar's own token. The main calendar's stays
in scan_jobs.last_calendar_cursor, so nothing is read again after the upgrade, and the
release before this one still finds it if the app is rolled back.

The rest of diary_calendar_filters' new columns are for the calendars an owner chooses in
settings: its name, when it was last read and what went wrong, and which of its past events
the name rule may use (workers/name_picks.py). A diary with no rows reads the main calendar.
No production diary has rows: nothing wrote them before this release.

Revision ID: 0050
Revises: 0052
Create Date: 2026-12-22
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0050"
down_revision = "0052"
branch_labels = None
depends_on = None

_HAS_ID = sa.text("external_id IS NOT NULL")


def upgrade() -> None:
    op.add_column(
        "events", sa.Column("calendar_id", sa.Text(), nullable=False, server_default="primary")
    )
    op.create_index(
        "ix_events_diary_source_calendar_external_id",
        "events",
        ["diary_id", "source", "calendar_id", "external_id"],
        unique=True,
        postgresql_where=_HAS_ID,
    )
    op.drop_index("ix_events_diary_source_external_id", table_name="events")
    op.add_column("diary_calendar_filters", sa.Column("name", sa.Text()))
    op.add_column("diary_calendar_filters", sa.Column("sync_token", sa.Text()))
    op.add_column("diary_calendar_filters", sa.Column("last_read_at", sa.DateTime(timezone=True)))
    op.add_column(
        "diary_calendar_filters",
        sa.Column("choose_past", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column("diary_calendar_filters", sa.Column("past_until", sa.DateTime(timezone=True)))
    op.add_column("diary_calendar_filters", sa.Column("problem", sa.String(10)))
    op.create_check_constraint(
        "ck_diary_calendar_filters_problem",
        "diary_calendar_filters",
        "problem IS NULL OR problem IN ('gone','failed')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_diary_calendar_filters_problem", "diary_calendar_filters")
    for column in ("problem", "past_until", "choose_past", "last_read_at", "sync_token", "name"):
        op.drop_column("diary_calendar_filters", column)
    # The old key has room for one copy: the one on an entry, else the main calendar's.
    op.execute(
        """
        DELETE FROM events WHERE id IN (
            SELECT id FROM (
                SELECT id, row_number() OVER (
                    PARTITION BY diary_id, source, external_id
                    ORDER BY entry_id IS NULL, calendar_id <> 'primary', created_at, id
                ) AS n
                FROM events WHERE external_id IS NOT NULL AND diary_id IS NOT NULL
            ) copies WHERE n > 1
        )
        """
    )
    op.create_index(
        "ix_events_diary_source_external_id",
        "events",
        ["diary_id", "source", "external_id"],
        unique=True,
        postgresql_where=_HAS_ID,
    )
    op.drop_index("ix_events_diary_source_calendar_external_id", table_name="events")
    op.drop_column("events", "calendar_id")
