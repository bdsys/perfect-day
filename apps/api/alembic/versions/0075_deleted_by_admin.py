"""Accounts deleted in the admin panel are erased after 7 days (row 142).

They get the same date as an account its owner deletes. `users.deleted_by_admin` says who
did it, because only the owner may undo their own deletion; `deletion_records.by_admin`
keeps that through a restored backup.

Accounts deleted in the panel before this have no date, and this gives them none: whether
to erase those is Andrew's to say.

**Rolling the app back** needs no downgrade, but the release before this lets such a person
undo the deletion by signing in.

Revision ID: 0075
Revises: 0074
Create Date: 2026-12-27
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0075"
down_revision = "0074"
branch_labels = None
depends_on = None

_FUNCTION = """
CREATE OR REPLACE FUNCTION record_account_deletion() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE r record;
BEGIN
  IF current_setting('perfectday.replaying', true) = 'on' THEN RETURN NULL; END IF;
  IF TG_OP = 'DELETE' THEN r := OLD; ELSE r := NEW; END IF;
  INSERT INTO deletion_records (subject, subject_id, gone, deleted_at, hard_delete_after{column})
  VALUES ('account', r.id, TG_OP = 'DELETE', r.deleted_at, r.hard_delete_after{value});
  RETURN NULL;
END $$
"""


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("deleted_by_admin", sa.Boolean(), nullable=False, server_default="false"),
    )
    op.add_column("deletion_records", sa.Column("by_admin", sa.Boolean(), nullable=True))
    op.execute(_FUNCTION.format(column=", by_admin", value=", r.deleted_by_admin"))


def downgrade() -> None:
    op.execute(_FUNCTION.format(column="", value=""))
    op.drop_column("deletion_records", "by_admin")
    op.drop_column("users", "deleted_by_admin")
