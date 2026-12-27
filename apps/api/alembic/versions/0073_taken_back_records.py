"""Small things people delete, turn off or replace, for a restored backup (row 141).

A second list beside `deletion_records` (0069), which keeps to accounts, diaries, entries,
photos, people and links: this one also has comments, wishes, a changed password and the
like (services/taken_back.py). Triggers write it, in the change's own transaction. Random
ids, dates and the kind of thing only: for a password, that it changed, never its hash.

A table of its own so that an older release, which refuses kinds it doesn't know in
`deletion_records`, can still restore an older night. No CHECK on `subject`, for the same
reason. Rolling the app back needs no downgrade; a downgrade throws this list away.

Revision ID: 0073
Revises: 0058
Create Date: 2026-12-27
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0073"
down_revision = "0058"
branch_labels = None
depends_on = None

STATUS_KEY = "taken_back"

# perfectday.replaying and perfectday.cascading: see migration 0069.
_FUNCTIONS = {
    # 'back' (made again, turned on again) only matters where a 'gone' was written before.
    "record_taken_back(text, uuid, boolean)": """
    CREATE FUNCTION record_taken_back(kind text, thing uuid, is_gone boolean)
    RETURNS void LANGUAGE plpgsql AS $$
    BEGIN
      IF current_setting('perfectday.replaying', true) = 'on' THEN RETURN; END IF;
      IF is_gone OR EXISTS (
        SELECT 1 FROM taken_back_records t WHERE t.subject = kind AND t.subject_id = thing
      ) THEN
        INSERT INTO taken_back_records (subject, subject_id, state)
        VALUES (kind, thing, CASE WHEN is_gone THEN 'gone' ELSE 'back' END);
      END IF;
    END $$
    """,
    # A row that is deleted, or (an invitation's link) whose old value stops counting.
    "taken_back_row()": """
    CREATE FUNCTION taken_back_row() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF TG_OP = 'DELETE' AND current_setting('perfectday.cascading', true) = 'on'
      THEN RETURN NULL; END IF;
      PERFORM record_taken_back(TG_ARGV[0], OLD.id, true);
      RETURN NULL;
    END $$
    """,
    # A row without an id: the entry's and the one in the column the second argument names.
    "taken_back_pair()": """
    CREATE FUNCTION taken_back_pair() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE r jsonb;
    BEGIN
      IF TG_OP = 'DELETE' THEN
        IF current_setting('perfectday.cascading', true) = 'on' THEN RETURN NULL; END IF;
        r := to_jsonb(OLD);
      ELSE
        r := to_jsonb(NEW);
      END IF;
      PERFORM record_taken_back(
        TG_ARGV[0], md5((r->>'entry_id') || (r->>TG_ARGV[1]))::uuid, TG_OP = 'DELETE');
      RETURN NULL;
    END $$
    """,
    "taken_back_account_setting()": """
    CREATE FUNCTION taken_back_account_setting() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF OLD.password_hash IS NOT NULL AND NEW.password_hash IS DISTINCT FROM OLD.password_hash
      THEN PERFORM record_taken_back('password', NEW.id, true); END IF;
      IF NEW.notify_roundup <> OLD.notify_roundup
      THEN PERFORM record_taken_back('roundup', NEW.id, NOT NEW.notify_roundup); END IF;
      -- The family sees the picture in use. Not when its file was lost.
      IF NEW.avatar_s3_key IS DISTINCT FROM OLD.avatar_s3_key
         AND current_setting('perfectday.cascading', true) IS DISTINCT FROM 'on'
      THEN
        PERFORM record_taken_back(
          'picture_in_use', a.id, a.s3_key IS NOT DISTINCT FROM OLD.avatar_s3_key)
        FROM user_avatars a WHERE a.s3_key IN (OLD.avatar_s3_key, NEW.avatar_s3_key);
      END IF;
      RETURN NULL;
    END $$
    """,
    "taken_back_diary_setting()": """
    CREATE FUNCTION taken_back_diary_setting() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF NEW.scan_enabled <> OLD.scan_enabled AND (
        NEW.scan_enabled
        -- Off because it went to the trash or to someone else: `deletion_records` has that.
        OR (OLD.deleted_at, OLD.owner_user_id)
           IS NOT DISTINCT FROM (NEW.deleted_at, NEW.owner_user_id)
      )
      THEN PERFORM record_taken_back('scanning', NEW.id, NOT NEW.scan_enabled); END IF;
      IF (NEW.birth_date IS NULL) <> (OLD.birth_date IS NULL)
      THEN PERFORM record_taken_back('birth_date', NEW.id, NEW.birth_date IS NULL); END IF;
      IF (NEW.lat IS NULL) <> (OLD.lat IS NULL)
      THEN PERFORM record_taken_back('home_place', NEW.id, NEW.lat IS NULL); END IF;
      RETURN NULL;
    END $$
    """,
    # The main calendar goes by its diary: a diary without rows reads it all the same. Its
    # row deleted (a hand-over) means it is read again, so that is written down too.
    "taken_back_calendar()": """
    CREATE FUNCTION taken_back_calendar() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF TG_OP = 'DELETE' THEN
        IF OLD.google_calendar_id = 'primary'
        THEN PERFORM record_taken_back('main_calendar', OLD.diary_id, false); END IF;
      ELSIF NEW.google_calendar_id = 'primary' THEN
        PERFORM record_taken_back('main_calendar', NEW.diary_id, NOT NEW.enabled);
      ELSE
        PERFORM record_taken_back('calendar', NEW.id, NOT NEW.enabled);
      END IF;
      RETURN NULL;
    END $$
    """,
    "taken_back_party_on()": """
    CREATE FUNCTION taken_back_party_on() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      PERFORM record_taken_back('party_on', NEW.id, NEW.cancelled_at IS NOT NULL);
      RETURN NULL;
    END $$
    """,
}

# kind, table: a row somebody deletes. Not one that goes along through a foreign key
# (pg_trigger_depth): what it hangs on has its own record.
_ROWS = [
    ("comment", "entry_comments"),
    ("wish_list", "wish_lists"),
    ("wish", "wish_list_items"),
    ("wish_claim", "wish_list_claims"),
    ("party", "parties"),
    ("party_question", "party_questions"),
    ("party_answer", "party_rsvps"),
    ("guest_photo", "guest_photos"),
    ("profile_picture", "user_avatars"),
    ("rule", "auto_creation_rules"),
    ("message", "developer_messages"),
    ("sign_in", "social_identities"),
    ("google_connection", "oauth_tokens"),
]
_PAIRS = [("reaction", "entry_reactions", "user_id"), ("entry_photo", "entry_photos", "photo_id")]

_TRIGGERS: list[tuple[str, str, str]] = [
    *(
        (
            f"trg_{table}_taken_back",
            table,
            f"AFTER DELETE ON {table} FOR EACH ROW WHEN (pg_trigger_depth() = 0) "
            f"EXECUTE FUNCTION taken_back_row('{kind}')",
        )
        for kind, table in _ROWS
    ),
    *(
        (
            f"trg_{table}_{event.lower()}_taken_back",
            table,
            f"AFTER {event} ON {table} FOR EACH ROW WHEN (pg_trigger_depth() = 0) "
            f"EXECUTE FUNCTION taken_back_pair('{kind}', '{column}')",
        )
        for kind, table, column in _PAIRS
        for event in ("DELETE", "INSERT")
    ),
    (
        "trg_invitations_link_taken_back",
        "invitations",
        """AFTER UPDATE OF token ON invitations FOR EACH ROW
        WHEN (OLD.token IS DISTINCT FROM NEW.token)
        EXECUTE FUNCTION taken_back_row('invitation_link')""",
    ),
    (
        "trg_users_taken_back",
        "users",
        """AFTER UPDATE OF password_hash, notify_roundup, avatar_s3_key ON users FOR EACH ROW
        WHEN ((OLD.password_hash, OLD.notify_roundup, OLD.avatar_s3_key)
              IS DISTINCT FROM (NEW.password_hash, NEW.notify_roundup, NEW.avatar_s3_key))
        EXECUTE FUNCTION taken_back_account_setting()""",
    ),
    (
        "trg_diaries_taken_back",
        "diaries",
        """AFTER UPDATE OF scan_enabled, birth_date, lat ON diaries FOR EACH ROW
        WHEN ((OLD.scan_enabled, OLD.birth_date, OLD.lat)
              IS DISTINCT FROM (NEW.scan_enabled, NEW.birth_date, NEW.lat))
        EXECUTE FUNCTION taken_back_diary_setting()""",
    ),
    (
        "trg_diary_calendar_filters_taken_back",
        "diary_calendar_filters",
        """AFTER UPDATE OF enabled ON diary_calendar_filters FOR EACH ROW
        WHEN (OLD.enabled IS DISTINCT FROM NEW.enabled)
        EXECUTE FUNCTION taken_back_calendar()""",
    ),
    (
        "trg_diary_calendar_filters_gone_taken_back",
        "diary_calendar_filters",
        """AFTER DELETE ON diary_calendar_filters FOR EACH ROW WHEN (pg_trigger_depth() = 0)
        EXECUTE FUNCTION taken_back_calendar()""",
    ),
    (
        "trg_parties_on_taken_back",
        "parties",
        """AFTER UPDATE OF cancelled_at ON parties FOR EACH ROW
        WHEN ((OLD.cancelled_at IS NULL) <> (NEW.cancelled_at IS NULL))
        EXECUTE FUNCTION taken_back_party_on()""",
    ),
]

# What is off today: a night from before this table can only learn it from here.
_STARTING_POINT = [
    ("roundup", "SELECT id FROM users WHERE NOT notify_roundup"),
    ("scanning", "SELECT id FROM diaries WHERE NOT scan_enabled AND deleted_at IS NULL"),
    ("party_on", "SELECT id FROM parties WHERE cancelled_at IS NOT NULL"),
    (
        "main_calendar",
        "SELECT diary_id FROM diary_calendar_filters "
        "WHERE NOT enabled AND google_calendar_id = 'primary'",
    ),
    (
        "calendar",
        "SELECT id FROM diary_calendar_filters "
        "WHERE NOT enabled AND google_calendar_id <> 'primary'",
    ),
]


def upgrade() -> None:
    uuid_type = postgresql.UUID(as_uuid=True)
    op.create_table(
        "taken_back_records",
        sa.Column("id", uuid_type, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("seq", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column(
            "at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("clock_timestamp()"),
        ),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("subject_id", uuid_type, nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
    )
    op.create_index(
        "ix_taken_back_records_subject", "taken_back_records", ["subject", "subject_id", "seq"]
    )
    for body in _FUNCTIONS.values():
        op.execute(body)
    for name, _, definition in _TRIGGERS:
        op.execute(f"CREATE TRIGGER {name} {definition}")
    for kind, ids in _STARTING_POINT:
        op.execute(
            "INSERT INTO taken_back_records (subject, subject_id, state) "
            f"SELECT '{kind}', found.*, 'gone' FROM ({ids}) AS found"
        )
    op.execute(
        f"""
        INSERT INTO admin_status (key, value, updated_at)
        VALUES ('{STATUS_KEY}', jsonb_build_object('since', now()), now())
        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()
        """
    )


def downgrade() -> None:
    for name, table, _ in _TRIGGERS:
        op.execute(f"DROP TRIGGER {name} ON {table}")
    for signature in _FUNCTIONS:
        op.execute(f"DROP FUNCTION {signature}")
    op.drop_table("taken_back_records")
    op.execute(f"DELETE FROM admin_status WHERE key = '{STATUS_KEY}'")
