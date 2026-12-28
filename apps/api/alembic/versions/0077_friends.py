"""Friends (row 147): who is friends with whom, the links that make them, and who put a friend
in a diary.

Starts with a friendship for each owner and each person in their diaries (Andrew, 2026-12-28),
never between two people who are only in the same diary.

Additive: the release before this works on the schema and does nothing with it. Friends made
or removed with that release running stay as they were.

Revision ID: 0077
Revises: 0076
Create Date: 2026-12-28
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0077"
down_revision = "0076"
branch_labels = None
depends_on = None

_UUID = postgresql.UUID(as_uuid=True)
_TIME = sa.DateTime(timezone=True)

# For a restored backup (row 141): a removed friend and a used or turned-off link stay so. A
# pair is known by its two people, not by its row: this migration, run on a night from before
# it, gives the same pair another row. The lower id first, as the row has them.
_PAIR = """
CREATE FUNCTION taken_back_friend() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE r friendships;
BEGIN
  IF TG_OP = 'DELETE' THEN
    IF current_setting('perfectday.cascading', true) = 'on' THEN RETURN NULL; END IF;
    r := OLD;
  ELSE
    r := NEW;
  END IF;
  PERFORM record_taken_back(
    'friend', md5(r.user_a_id::text || r.user_b_id::text)::uuid, TG_OP = 'DELETE');
  RETURN NULL;
END $$
"""
_TRIGGERS = [
    (
        "trg_friendships_taken_back",
        "friendships",
        """AFTER INSERT OR DELETE ON friendships FOR EACH ROW WHEN (pg_trigger_depth() = 0)
        EXECUTE FUNCTION taken_back_friend()""",
    ),
    (
        "trg_friend_links_taken_back",
        "friend_links",
        """AFTER UPDATE OF revoked_at, accepted_at ON friend_links FOR EACH ROW
        WHEN (OLD.revoked_at IS NULL AND OLD.accepted_at IS NULL
              AND (NEW.revoked_at IS NOT NULL OR NEW.accepted_at IS NOT NULL))
        EXECUTE FUNCTION taken_back_row('friend_link')""",
    ),
]


def _user(name: str, *, nullable: bool = False, gone: str = "CASCADE") -> sa.Column:
    return sa.Column(name, _UUID, sa.ForeignKey("users.id", ondelete=gone), nullable=nullable)


def upgrade() -> None:
    op.create_table(
        "friendships",
        sa.Column("id", _UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        _user("user_a_id"),
        _user("user_b_id"),
        sa.Column("created_at", _TIME, server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("user_a_id", "user_b_id", name="uq_friendships_pair"),
        sa.CheckConstraint("user_a_id < user_b_id", name="ck_friendships_order"),
    )
    op.create_index("ix_friendships_user_b_id", "friendships", ["user_b_id"])
    op.create_table(
        "friend_links",
        sa.Column("id", _UUID, primary_key=True),
        _user("user_id"),
        sa.Column("token_hash", sa.Text(), unique=True, nullable=False),
        sa.Column("token_encrypted", sa.LargeBinary(), nullable=False),
        sa.Column("expires_at", _TIME, nullable=False),
        sa.Column("accepted_at", _TIME),
        _user("accepted_by_user_id", nullable=True, gone="SET NULL"),
        sa.Column("revoked_at", _TIME),
        sa.Column("created_at", _TIME, server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", _TIME, server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_friend_links_user_id", "friend_links", ["user_id"])
    op.create_index("ix_friend_links_accepted_by", "friend_links", ["accepted_by_user_id"])
    op.add_column("diary_permissions", _user("added_by_user_id", nullable=True, gone="SET NULL"))
    op.create_index("ix_diary_permissions_added_by", "diary_permissions", ["added_by_user_id"])
    op.execute(
        """
        INSERT INTO friendships (user_a_id, user_b_id)
        SELECT DISTINCT LEAST(d.owner_user_id, p.user_id), GREATEST(d.owner_user_id, p.user_id)
        FROM diary_permissions p JOIN diaries d ON d.id = p.diary_id
        WHERE d.owner_user_id <> p.user_id
        """
    )
    op.execute(_PAIR)
    for name, _, definition in _TRIGGERS:
        op.execute(f"CREATE TRIGGER {name} {definition}")


def downgrade() -> None:
    for name, table, _ in _TRIGGERS:
        op.execute(f"DROP TRIGGER {name} ON {table}")
    op.execute("DROP FUNCTION taken_back_friend()")
    op.drop_index("ix_diary_permissions_added_by", table_name="diary_permissions")
    op.drop_column("diary_permissions", "added_by_user_id")
    op.drop_table("friend_links")
    op.drop_table("friendships")
    op.execute("DELETE FROM taken_back_records WHERE subject IN ('friend', 'friend_link')")
