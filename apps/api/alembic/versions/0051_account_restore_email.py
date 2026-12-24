"""Row 49: the emailed restore link for a deleted account.

Two checks gain one value each: email_outbox.kind "account_restore" and
email_tokens.purpose "restore". No new tables or columns. The previous release never
writes either value and sends any kind it finds waiting, so rolling the app back needs no
downgrade.

Revision ID: 0051
Revises: 0057
Create Date: 2026-12-22
"""

from __future__ import annotations

from alembic import op

revision = "0051"
down_revision = "0057"
branch_labels = None
depends_on = None

_KIND = "ck_email_outbox_kind"
_PURPOSE = "ck_email_tokens_purpose"


def _set_checks(kinds: str, purposes: str) -> None:
    op.drop_constraint(_KIND, "email_outbox", type_="check")
    op.create_check_constraint(_KIND, "email_outbox", f"kind IN ({kinds})")
    op.drop_constraint(_PURPOSE, "email_tokens", type_="check")
    op.create_check_constraint(_PURPOSE, "email_tokens", f"purpose IN ({purposes})")


def upgrade() -> None:
    _set_checks(
        "'confirm_email','password_reset','weekly_roundup','account_restore'",
        "'confirm','reset','restore'",
    )


def downgrade() -> None:
    # The old checks refuse these rows. Restoring by signing in still works without them.
    op.execute("DELETE FROM email_outbox WHERE kind = 'account_restore'")
    op.execute("DELETE FROM email_tokens WHERE purpose = 'restore'")
    _set_checks("'confirm_email','password_reset','weekly_roundup'", "'confirm','reset'")
