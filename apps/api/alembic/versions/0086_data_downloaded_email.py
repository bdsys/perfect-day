"""Row 159: the email after "Download my data".

email_outbox.kind gains "data_downloaded". No new tables or columns. The release before never
writes it and sends any kind it finds waiting, so rolling the app back needs no downgrade.

Revision ID: 0086
Revises: 0085
Create Date: 2026-12-30
"""

from __future__ import annotations

from alembic import op

revision = "0086"
down_revision = "0085"
branch_labels = None
depends_on = None

_KIND = "ck_email_outbox_kind"
_BEFORE = "'confirm_email','password_reset','weekly_roundup','account_restore'"


def _set_check(kinds: str) -> None:
    op.drop_constraint(_KIND, "email_outbox", type_="check")
    op.create_check_constraint(_KIND, "email_outbox", f"kind IN ({kinds})")


def upgrade() -> None:
    _set_check(f"{_BEFORE},'data_downloaded'")


def downgrade() -> None:
    op.execute("DELETE FROM email_outbox WHERE kind = 'data_downloaded'")
    _set_check(_BEFORE)
