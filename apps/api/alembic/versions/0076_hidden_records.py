"""Who may see an entry, and an editor made view-only, for a restored backup (row 141).

Two more kinds in `taken_back_records` (0073), whose `state` says what the thing became:
`entry_hidden` ("just_us" or "draft") and `member_viewer` ("viewer"), or "back" once it is as
wide as it was. services/taken_back.py puts them back after a restore, and only ever makes
something narrower. Random ids and the state only.

Rolling the app back needs no downgrade: the release before this keeps the records and does
nothing with them.

Revision ID: 0076
Revises: 0075
Create Date: 2026-12-27
"""

from __future__ import annotations

from alembic import op

revision = "0076"
down_revision = "0075"
branch_labels = None
depends_on = None

_FUNCTIONS = {
    # Written when something is hidden, and from then on at every change of it. Everyday use
    # (a draft published) writes nothing, except after a restore without the list, until the
    # list is put over it (services/deletion_replay.py): the table can't know then what was
    # hidden before, and what is shared again since must count.
    # Unlike 0073's settings these also mind perfectday.cascading.
    "record_taken_back_state(text, uuid, text, boolean)": """
    CREATE FUNCTION record_taken_back_state(kind text, thing uuid, new_state text, was_open boolean)
    RETURNS void LANGUAGE plpgsql AS $$
    BEGIN
      IF current_setting('perfectday.replaying', true) = 'on'
         OR current_setting('perfectday.cascading', true) = 'on'
      THEN RETURN; END IF;
      IF was_open OR EXISTS (
        SELECT 1 FROM taken_back_records t WHERE t.subject = kind AND t.subject_id = thing
      ) OR EXISTS (
        SELECT 1 FROM admin_status s
        WHERE s.key = 'last_restore' AND s.value->>'ignore_before' IS NOT NULL
      ) THEN
        INSERT INTO taken_back_records (subject, subject_id, state)
        VALUES (kind, thing, new_state);
      END IF;
    END $$
    """,
    "taken_back_entry_status()": """
    CREATE FUNCTION taken_back_entry_status() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      PERFORM record_taken_back_state(
        'entry_hidden', NEW.id,
        CASE NEW.status WHEN 'published' THEN 'back' ELSE NEW.status END,
        OLD.status = 'published');
      RETURN NULL;
    END $$
    """,
    # Also the invitation they came in with: on a night from before they accepted it, it
    # would make them an editor again.
    "taken_back_member_role()": """
    CREATE FUNCTION taken_back_member_role() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      PERFORM record_taken_back_state(
        'member_viewer', found.id,
        CASE NEW.role WHEN 'editor' THEN 'back' ELSE NEW.role END,
        OLD.role = 'editor')
      FROM (
        SELECT NEW.id
        UNION ALL
        SELECT i.id FROM invitations i
        WHERE i.diary_id = NEW.diary_id AND i.accepted_by_user_id = NEW.user_id
          AND i.role = 'editor'
      ) AS found;
      RETURN NULL;
    END $$
    """,
}

_TRIGGERS = [
    (
        "trg_entries_status_taken_back",
        "entries",
        """AFTER UPDATE OF status ON entries FOR EACH ROW
        WHEN (OLD.status IS DISTINCT FROM NEW.status)
        EXECUTE FUNCTION taken_back_entry_status()""",
    ),
    (
        "trg_diary_permissions_role_taken_back",
        "diary_permissions",
        """AFTER UPDATE OF role ON diary_permissions FOR EACH ROW
        WHEN (OLD.role IS DISTINCT FROM NEW.role)
        EXECUTE FUNCTION taken_back_member_role()""",
    ),
]

# What is narrow today: a night from before this can only learn it from here. It does nothing
# to what was as narrow that night, so too many is no harm.
_STARTING_POINT = [
    # A draft that somebody published once was unpublished. Who published is only known since
    # 2026-12-19 (row 121), so every older draft counts.
    """
    INSERT INTO taken_back_records (subject, subject_id, state)
    SELECT 'entry_hidden', id, status FROM entries
    WHERE status = 'just_us'
       OR (status = 'draft'
           AND (published_by_user_id IS NOT NULL OR created_at < '2026-12-20 00:00+00'))
    """,
    """
    INSERT INTO taken_back_records (subject, subject_id, state)
    SELECT 'member_viewer', id, 'viewer' FROM diary_permissions WHERE role = 'viewer'
    """,
    """
    INSERT INTO taken_back_records (subject, subject_id, state)
    SELECT 'member_viewer', i.id, 'viewer'
    FROM invitations i
    JOIN diary_permissions p ON p.diary_id = i.diary_id AND p.user_id = i.accepted_by_user_id
    WHERE i.role = 'editor' AND p.role = 'viewer'
    """,
]


def upgrade() -> None:
    for body in _FUNCTIONS.values():
        op.execute(body)
    for name, _, definition in _TRIGGERS:
        op.execute(f"CREATE TRIGGER {name} {definition}")
    for statement in _STARTING_POINT:
        op.execute(statement)


def downgrade() -> None:
    for name, table, _ in _TRIGGERS:
        op.execute(f"DROP TRIGGER {name} ON {table}")
    for signature in _FUNCTIONS:
        op.execute(f"DROP FUNCTION {signature}")
    # Nobody would keep them right from here on.
    op.execute("DELETE FROM taken_back_records WHERE subject IN ('entry_hidden', 'member_viewer')")
