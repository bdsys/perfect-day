"""parties, party_rsvps; public_links may point at a party

Revision ID: 0024
Revises: 0023
Create Date: 2026-12-01
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None


def _ts() -> list[sa.Column]:
    return [
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    ]


def upgrade() -> None:
    op.drop_constraint("ck_public_links_kind", "public_links", type_="check")
    op.create_check_constraint(
        "ck_public_links_kind", "public_links", "kind IN ('wish_list','party')"
    )

    op.create_table(
        "parties",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "diary_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("diaries.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("title", sa.String(120), nullable=False),
        sa.Column("party_date", sa.Date(), nullable=False),
        sa.Column("start_time", sa.Time(), nullable=False),
        sa.Column("end_time", sa.Time(), nullable=True),
        sa.Column("place", sa.String(300), nullable=True),
        sa.Column("note", sa.String(500), nullable=True),
        sa.Column("rsvp_by", sa.Date(), nullable=True),
        sa.Column(
            "wish_list_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("wish_lists.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("no_gifts", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("status", sa.String(10), nullable=False, server_default="draft"),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_by_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        *_ts(),
        sa.CheckConstraint("status IN ('draft','published')", name="ck_parties_status"),
        sa.CheckConstraint("NOT (no_gifts AND wish_list_id IS NOT NULL)", name="ck_parties_gifts"),
        sa.CheckConstraint("end_time IS NULL OR end_time > start_time", name="ck_parties_times"),
    )
    op.create_index("ix_parties_diary_id", "parties", ["diary_id"])

    op.create_table(
        "party_rsvps",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "party_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("parties.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("name", sa.String(60), nullable=True),
        sa.Column("answer", sa.String(5), nullable=False),
        sa.Column("adults", sa.SmallInteger(), nullable=False, server_default="0"),
        sa.Column("children", sa.SmallInteger(), nullable=False, server_default="0"),
        sa.Column("food_note", sa.String(500), nullable=True),
        sa.Column("secret_hash", sa.Text(), nullable=True, unique=True),
        *_ts(),
        sa.CheckConstraint("answer IN ('yes','no','maybe')", name="ck_party_rsvps_answer"),
        sa.CheckConstraint("adults BETWEEN 0 AND 20", name="ck_party_rsvps_adults"),
        sa.CheckConstraint("children BETWEEN 0 AND 20", name="ck_party_rsvps_children"),
        sa.CheckConstraint("user_id IS NOT NULL OR name IS NOT NULL", name="ck_party_rsvps_who"),
    )
    op.create_index("ix_party_rsvps_party_id", "party_rsvps", ["party_id"])
    op.create_index(
        "uq_party_rsvps_party_user",
        "party_rsvps",
        ["party_id", "user_id"],
        unique=True,
        postgresql_where=sa.text("user_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_table("party_rsvps")
    op.drop_table("parties")
    op.execute("DELETE FROM public_links WHERE kind = 'party'")
    op.drop_constraint("ck_public_links_kind", "public_links", type_="check")
    op.create_check_constraint("ck_public_links_kind", "public_links", "kind IN ('wish_list')")
