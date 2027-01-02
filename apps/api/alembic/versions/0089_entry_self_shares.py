"""Row 169: entries that share themselves, set per rule.

entry_self_shares holds a draft's clock and whether somebody stopped it. users.notify_self_share
and the kind "self_share" in email_outbox are for the email when a clock starts. Additive: the release
before doesn't read it, so rolling the app back needs no downgrade; nothing shares itself then.
Once this release is back, a clock that ran out meanwhile gets a new 24 hours (TOO_LATE in
services/self_share.py), also on an entry that was unpublished on the old release.

Revision ID: 0089
Revises: 0088
Create Date: 2027-01-01
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0089"
down_revision = "0088"
branch_labels = None
depends_on = None


_KIND = "ck_email_outbox_kind"
_BEFORE = "'confirm_email','password_reset','weekly_roundup','account_restore','data_downloaded'"


# As in 0073: a restore from a backup repeats what was turned off since.
_RECORD = """
CREATE FUNCTION taken_back_self_share_email() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  PERFORM record_taken_back('self_share_email', NEW.id, NOT NEW.notify_self_share);
  RETURN NULL;
END $$
"""
_TRIGGER = """
CREATE TRIGGER trg_users_self_share_email_taken_back
AFTER UPDATE OF notify_self_share ON users FOR EACH ROW
WHEN (OLD.notify_self_share IS DISTINCT FROM NEW.notify_self_share)
EXECUTE FUNCTION taken_back_self_share_email()
"""


def _set_check(kinds: str) -> None:
    op.drop_constraint(_KIND, "email_outbox", type_="check")
    op.create_check_constraint(_KIND, "email_outbox", f"kind IN ({kinds})")


def upgrade() -> None:
    _set_check(f"{_BEFORE},'self_share'")
    op.add_column(
        "users",
        sa.Column("notify_self_share", sa.Boolean(), nullable=False, server_default="true"),
    )
    op.execute(_RECORD)
    op.execute(_TRIGGER)
    op.create_table(
        "entry_self_shares",
        sa.Column(
            "entry_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("entries.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("version", sa.Text()),
        sa.Column("shares_at", sa.DateTime(timezone=True)),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("stopped_at", sa.DateTime(timezone=True)),
        sa.Column(
            "stopped_by_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
        ),
        sa.Column("shared_at", sa.DateTime(timezone=True)),
        sa.Column("emailed_at", sa.DateTime(timezone=True)),
        sa.Column("shared_with", sa.Integer()),
    )
    op.create_index(
        "ix_entry_self_shares_stopped_by_user_id", "entry_self_shares", ["stopped_by_user_id"]
    )
    op.create_index(
        "ix_entry_self_shares_running",
        "entry_self_shares",
        ["shares_at"],
        postgresql_where=sa.text("shares_at IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_table("entry_self_shares")
    op.execute("DROP TRIGGER trg_users_self_share_email_taken_back ON users")
    op.execute("DROP FUNCTION taken_back_self_share_email()")
    op.drop_column("users", "notify_self_share")
    op.execute("DELETE FROM email_outbox WHERE kind = 'self_share'")
    _set_check(_BEFORE)
