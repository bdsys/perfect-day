"""Row 166: replies to comments, and reactions on comments.

entry_comments gains reply_to_id: the comment a reply is under, one level deep. New table
comment_reactions, as entry_reactions. Additive: the release before shows replies as ordinary
comments and knows nothing of the new reactions, so rolling the app back needs no downgrade.

Revision ID: 0087
Revises: 0086
Create Date: 2026-12-30
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0087"
down_revision = "0086"
branch_labels = None
depends_on = None

_UUID = postgresql.UUID(as_uuid=True)


def upgrade() -> None:
    op.add_column("entry_comments", sa.Column("reply_to_id", _UUID))
    op.create_foreign_key(
        "fk_entry_comments_reply_to",
        "entry_comments",
        "entry_comments",
        ["reply_to_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "ix_entry_comments_reply_to",
        "entry_comments",
        ["reply_to_id", "created_at"],
        postgresql_where=sa.text("reply_to_id IS NOT NULL"),
    )
    op.create_table(
        "comment_reactions",
        sa.Column("comment_id", _UUID, sa.ForeignKey("entry_comments.id", ondelete="CASCADE")),
        sa.Column("user_id", _UUID, sa.ForeignKey("users.id", ondelete="CASCADE")),
        sa.Column("kind", sa.String(5), nullable=False),
        sa.Column(
            "reacted_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("comment_id", "user_id", name="pk_comment_reactions"),
        sa.CheckConstraint(
            "kind IN ('like','love','laugh','cry','yay')", name="ck_comment_reactions_kind"
        ),
    )
    op.create_index("ix_comment_reactions_user_id", "comment_reactions", ["user_id"])
    # For a restored backup (row 141): a reaction taken back stays away. As taken_back_pair(),
    # which knows only rows that hang on an entry.
    op.execute(
        """
        CREATE FUNCTION taken_back_comment_reaction() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE r comment_reactions;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            IF current_setting('perfectday.cascading', true) = 'on' THEN RETURN NULL; END IF;
            r := OLD;
          ELSE
            r := NEW;
          END IF;
          PERFORM record_taken_back(
            'comment_reaction', md5(r.comment_id::text || r.user_id::text)::uuid,
            TG_OP = 'DELETE');
          RETURN NULL;
        END $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_comment_reactions_taken_back
        AFTER INSERT OR DELETE ON comment_reactions FOR EACH ROW WHEN (pg_trigger_depth() = 0)
        EXECUTE FUNCTION taken_back_comment_reaction()
        """
    )


def downgrade() -> None:
    op.drop_table("comment_reactions")
    op.execute("DROP FUNCTION taken_back_comment_reaction()")
    op.execute("DELETE FROM taken_back_records WHERE subject = 'comment_reaction'")
    op.execute("DELETE FROM entry_comments WHERE reply_to_id IS NOT NULL")
    op.drop_column("entry_comments", "reply_to_id")
