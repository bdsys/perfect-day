"""Every calendar is read once more in full, to learn which stored events are private.

Google marks an event private in its `visibility`, which was not stored before this release.
A sync token only brings changes, so the tokens are cleared: the next scan reads the last 90
days and the next 90 again, and each stored event gets the flag. Nothing else about an event
that didn't change is touched, and no draft is written again.

The deploy stops the worker before it migrates, so no scan of the old release can save a
token in between.

Until then an event without the flag makes no draft: it may be private
(services/private_events.py).

Going back needs nothing: the release before ignores the flag, and its next scan is a full
read too. Nor does coming forward again: this doesn't run twice, but a scan notices the events
the older release stored without the flag, and reads their calendar whole
(workers/calendar_sync.py).

Revision ID: 0058
Revises: 0050
Create Date: 2026-12-23
"""

from __future__ import annotations

from alembic import op

revision = "0058"
down_revision = "0050"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "UPDATE scan_jobs SET last_calendar_cursor = NULL WHERE last_calendar_cursor IS NOT NULL"
    )
    op.execute(
        "UPDATE diary_calendar_filters SET sync_token = NULL WHERE sync_token IS NOT NULL"
    )


def downgrade() -> None:
    # The tokens can't be brought back, and needn't be: without one a scan reads everything.
    pass
