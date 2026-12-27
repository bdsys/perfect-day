"""The list of deletions a restored backup is put right with (row 67).

A backup holds everything as it was that night, so restoring one would bring back what
families deleted since. Triggers write one row per change to `deletion_records`, in the
change's own transaction, whichever code path or tool made it. Random ids, dates and flags
only. No foreign keys on purpose: a row has to outlive what it is about.

What is already deleted or waiting today is written down once, as the starting point.
Rolling the app back needs no downgrade: the previous release never reads the table, and
the triggers go on recording. A downgrade throws the list away.

Revision ID: 0069
Revises: 0064
Create Date: 2026-12-27
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0069"
down_revision = "0064"
branch_labels = None
depends_on = None

SINCE_KEY = "deletions_recording_since"

# perfectday.replaying: a restore is putting old states back (services/deletion_replay.py).
# perfectday.cascading: what this transaction deletes goes with something recorded itself
# (services/deletion_records.py, GOES_WITH_IT). Both are only ever SET LOCAL.
_FUNCTIONS = [
    """
    CREATE FUNCTION record_account_deletion() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE r record;
    BEGIN
      IF current_setting('perfectday.replaying', true) = 'on' THEN RETURN NULL; END IF;
      IF TG_OP = 'DELETE' THEN r := OLD; ELSE r := NEW; END IF;
      INSERT INTO deletion_records (subject, subject_id, gone, deleted_at, hard_delete_after)
      VALUES ('account', r.id, TG_OP = 'DELETE', r.deleted_at, r.hard_delete_after);
      RETURN NULL;
    END $$
    """,
    """
    CREATE FUNCTION record_diary_deletion() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE r record;
    BEGIN
      IF current_setting('perfectday.replaying', true) = 'on' THEN RETURN NULL; END IF;
      IF TG_OP = 'DELETE' THEN r := OLD; ELSE r := NEW; END IF;
      INSERT INTO deletion_records (subject, subject_id, gone, deleted_at, hard_delete_after,
                                    owner_user_id, handover_to_user_id)
      VALUES ('diary', r.id, TG_OP = 'DELETE', r.deleted_at, r.hard_delete_after,
              r.owner_user_id, r.handover_to_user_id);
      RETURN NULL;
    END $$
    """,
    # Entries and photos; the trigger's argument says which.
    """
    CREATE FUNCTION record_item_deletion() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE r record;
    BEGIN
      IF current_setting('perfectday.replaying', true) = 'on'
         OR (TG_OP = 'DELETE' AND current_setting('perfectday.cascading', true) = 'on')
      THEN RETURN NULL; END IF;
      IF TG_OP = 'DELETE' THEN r := OLD; ELSE r := NEW; END IF;
      INSERT INTO deletion_records (subject, subject_id, gone, deleted_at)
      VALUES (TG_ARGV[0], r.id, TG_OP = 'DELETE', r.deleted_at);
      RETURN NULL;
    END $$
    """,
    # Someone taken off a diary, a link turned off, an invitation withdrawn. For a person,
    # also the invitation they came in with: a night from before they accepted it would let
    # them in again.
    """
    CREATE FUNCTION record_access_ended() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF current_setting('perfectday.replaying', true) = 'on'
         OR (TG_OP = 'DELETE' AND current_setting('perfectday.cascading', true) = 'on')
      THEN RETURN NULL; END IF;
      INSERT INTO deletion_records (subject, subject_id, gone) VALUES (TG_ARGV[0], OLD.id, true);
      IF TG_ARGV[0] = 'member' THEN
        INSERT INTO deletion_records (subject, subject_id, gone)
        SELECT 'invitation', i.id, true FROM invitations i
        WHERE i.diary_id = OLD.diary_id AND i.accepted_by_user_id = OLD.user_id;
      END IF;
      RETURN NULL;
    END $$
    """,
]

_TRIGGERS = [
    (
        "trg_users_deletion_record",
        "users",
        """AFTER UPDATE OF deleted_at, hard_delete_after ON users FOR EACH ROW
        WHEN ((OLD.deleted_at, OLD.hard_delete_after)
              IS DISTINCT FROM (NEW.deleted_at, NEW.hard_delete_after))
        EXECUTE FUNCTION record_account_deletion()""",
    ),
    (
        "trg_users_gone_record",
        "users",
        "AFTER DELETE ON users FOR EACH ROW EXECUTE FUNCTION record_account_deletion()",
    ),
    (
        "trg_diaries_deletion_record",
        "diaries",
        """AFTER UPDATE OF deleted_at, hard_delete_after, owner_user_id, handover_to_user_id
        ON diaries FOR EACH ROW
        WHEN ((OLD.deleted_at, OLD.hard_delete_after, OLD.owner_user_id, OLD.handover_to_user_id)
              IS DISTINCT FROM
              (NEW.deleted_at, NEW.hard_delete_after, NEW.owner_user_id, NEW.handover_to_user_id))
        EXECUTE FUNCTION record_diary_deletion()""",
    ),
    (
        "trg_diaries_gone_record",
        "diaries",
        "AFTER DELETE ON diaries FOR EACH ROW EXECUTE FUNCTION record_diary_deletion()",
    ),
    (
        "trg_entries_deletion_record",
        "entries",
        """AFTER UPDATE OF deleted_at ON entries FOR EACH ROW
        WHEN (OLD.deleted_at IS DISTINCT FROM NEW.deleted_at)
        EXECUTE FUNCTION record_item_deletion('entry')""",
    ),
    (
        "trg_entries_gone_record",
        "entries",
        "AFTER DELETE ON entries FOR EACH ROW EXECUTE FUNCTION record_item_deletion('entry')",
    ),
    (
        "trg_photos_deletion_record",
        "photos",
        """AFTER UPDATE OF deleted_at ON photos FOR EACH ROW
        WHEN (OLD.deleted_at IS DISTINCT FROM NEW.deleted_at)
        EXECUTE FUNCTION record_item_deletion('photo')""",
    ),
    (
        "trg_photos_gone_record",
        "photos",
        "AFTER DELETE ON photos FOR EACH ROW EXECUTE FUNCTION record_item_deletion('photo')",
    ),
    (
        "trg_diary_permissions_gone_record",
        "diary_permissions",
        """AFTER DELETE ON diary_permissions FOR EACH ROW
        EXECUTE FUNCTION record_access_ended('member')""",
    ),
    (
        "trg_invitations_gone_record",
        "invitations",
        """AFTER DELETE ON invitations FOR EACH ROW
        EXECUTE FUNCTION record_access_ended('invitation')""",
    ),
    (
        "trg_public_links_off_record",
        "public_links",
        """AFTER UPDATE OF revoked_at ON public_links FOR EACH ROW
        WHEN (OLD.revoked_at IS NULL AND NEW.revoked_at IS NOT NULL)
        EXECUTE FUNCTION record_access_ended('link')""",
    ),
    (
        "trg_public_links_gone_record",
        "public_links",
        """AFTER DELETE ON public_links FOR EACH ROW
        EXECUTE FUNCTION record_access_ended('link')""",
    ),
]

_STARTING_POINT = [
    """
    INSERT INTO deletion_records (subject, subject_id, gone, deleted_at, hard_delete_after)
    SELECT 'account', id, false, deleted_at, hard_delete_after FROM users
    WHERE deleted_at IS NOT NULL OR hard_delete_after IS NOT NULL
    """,
    """
    INSERT INTO deletion_records (subject, subject_id, gone, deleted_at, hard_delete_after,
                                  owner_user_id, handover_to_user_id)
    SELECT 'diary', id, false, deleted_at, hard_delete_after, owner_user_id, handover_to_user_id
    FROM diaries
    WHERE deleted_at IS NOT NULL OR hard_delete_after IS NOT NULL
       OR handover_to_user_id IS NOT NULL
    """,
    """
    INSERT INTO deletion_records (subject, subject_id, gone, deleted_at)
    SELECT 'entry', id, false, deleted_at FROM entries WHERE deleted_at IS NOT NULL
    """,
    """
    INSERT INTO deletion_records (subject, subject_id, gone, deleted_at)
    SELECT 'photo', id, false, deleted_at FROM photos WHERE deleted_at IS NOT NULL
    """,
    """
    INSERT INTO deletion_records (subject, subject_id, gone)
    SELECT 'link', id, true FROM public_links WHERE revoked_at IS NOT NULL
    """,
    # Diaries erased before this list: the one kind of erasure that was written down.
    """
    INSERT INTO deletion_records (subject, subject_id, gone)
    SELECT DISTINCT 'diary', a.target_id, true FROM audit_log a
    WHERE a.action = 'diary.hard_delete' AND a.target_id IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM diaries d WHERE d.id = a.target_id)
    """,
]


def upgrade() -> None:
    uuid_type = postgresql.UUID(as_uuid=True)
    moment = sa.DateTime(timezone=True)
    op.create_table(
        "deletion_records",
        sa.Column(
            "id", uuid_type, primary_key=True, server_default=sa.text("gen_random_uuid()")
        ),
        sa.Column("seq", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("at", moment, nullable=False, server_default=sa.text("clock_timestamp()")),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("subject_id", uuid_type, nullable=False),
        sa.Column("gone", sa.Boolean(), nullable=False),
        sa.Column("deleted_at", moment),
        sa.Column("hard_delete_after", moment),
        sa.Column("owner_user_id", uuid_type),
        sa.Column("handover_to_user_id", uuid_type),
        sa.CheckConstraint(
            "subject IN ('account','diary','entry','photo','member','link','invitation')",
            name="ck_deletion_records_subject",
        ),
    )
    op.create_index(
        "ix_deletion_records_subject", "deletion_records", ["subject", "subject_id", "seq"]
    )
    for statement in _FUNCTIONS:
        op.execute(statement)
    for name, _, definition in _TRIGGERS:
        op.execute(f"CREATE TRIGGER {name} {definition}")
    for statement in _STARTING_POINT:
        op.execute(statement)
    op.execute(
        f"""
        INSERT INTO admin_status (key, value, updated_at)
        VALUES ('{SINCE_KEY}', jsonb_build_object('since', now()), now())
        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()
        """
    )


def downgrade() -> None:
    for name, table, _ in _TRIGGERS:
        op.execute(f"DROP TRIGGER {name} ON {table}")
    op.execute(
        "DROP FUNCTION record_account_deletion, record_diary_deletion, "
        "record_item_deletion, record_access_ended"
    )
    op.drop_table("deletion_records")
    op.execute(f"DELETE FROM admin_status WHERE key = '{SINCE_KEY}'")
