"""Indexes behind four queries the app runs often.

Postgres does not index a foreign key's own column, so each of these read a whole table:

* scan_runs by diary, newest first: GET /v1/diaries/{id}/scan/runs, the admin Mailbox's
  "last scan", and deleting a diary. A diary adds a row every hour and none are removed.
* events by entry: every entry page and AI draft loads its entry's events, and deleting an
  entry deletes them. The other events indexes start with the diary.
* photos by owner, newest first: the photo library (GET /v1/photos). The unique index on
  the owner covers only photos that came from Google.
* diary_permissions by person: the list of diaries, the feed and the email round-up.
  The unique index starts with the diary.

The tables are small; plain CREATE INDEX takes a short lock. The previous release never
needs these, so this is safe to roll back past.

Revision ID: 0057
Revises: 0052
Create Date: 2026-12-23
"""

from __future__ import annotations

from alembic import op

revision = "0057"
down_revision = "0052"
branch_labels = None
depends_on = None

INDEXES = (
    ("ix_scan_runs_diary_started", "scan_runs", ["diary_id", "started_at"]),
    ("ix_events_entry_id", "events", ["entry_id"]),
    ("ix_photos_user_created", "photos", ["user_id", "created_at"]),
    ("ix_diary_permissions_user_id", "diary_permissions", ["user_id"]),
)


def upgrade() -> None:
    for name, table, columns in INDEXES:
        op.create_index(name, table, columns)


def downgrade() -> None:
    for name, table, _ in INDEXES:
        op.drop_index(name, table_name=table)
