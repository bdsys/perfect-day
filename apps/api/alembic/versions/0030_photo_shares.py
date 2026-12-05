"""Send photos to another parent: photo_shares, their items, and received_photos (row 72).

Also lets public_links hold kind 'photo_share' and photos hold source 'shared'. The previous
release keeps working: it never reads the new tables, and the wider checks only allow more.

Revision ID: 0030
Revises: 0029
Create Date: 2026-12-04
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None

UUID = postgresql.UUID(as_uuid=True)


def upgrade() -> None:
    op.create_table(
        "photo_shares",
        sa.Column("id", UUID, primary_key=True),
        sa.Column(
            "diary_id", UUID, sa.ForeignKey("diaries.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("entry_id", UUID, sa.ForeignKey("entries.id", ondelete="SET NULL")),
        sa.Column("created_by_user_id", UUID, sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("claimed_by_user_id", UUID, sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("claimed_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index("ix_photo_shares_diary_id", "photo_shares", ["diary_id"])

    op.create_table(
        "photo_share_items",
        sa.Column(
            "share_id",
            UUID,
            sa.ForeignKey("photo_shares.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("position", sa.Integer, primary_key=True),
        sa.Column("photo_id", UUID, sa.ForeignKey("photos.id", ondelete="SET NULL")),
    )

    op.create_table(
        "received_photos",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("share_id", UUID, sa.ForeignKey("photo_shares.id", ondelete="SET NULL")),
        sa.Column("source_photo_id", UUID, sa.ForeignKey("photos.id", ondelete="SET NULL")),
        sa.Column("photo_id", UUID, sa.ForeignKey("photos.id", ondelete="CASCADE")),
        sa.Column("from_name", sa.Text, nullable=False),
        sa.Column("status", sa.Text, nullable=False),
        sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
        sa.Column(
            "received_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "status IN ('processing','ready','failed')", name="ck_received_photos_status"
        ),
    )
    op.create_index("ix_received_photos_user_id_status", "received_photos", ["user_id", "status"])

    op.drop_constraint("ck_public_links_kind", "public_links", type_="check")
    op.create_check_constraint(
        "ck_public_links_kind",
        "public_links",
        "kind IN ('wish_list','party','photo_request','photo_share')",
    )
    op.drop_constraint("ck_photos_source", "photos", type_="check")
    op.create_check_constraint(
        "ck_photos_source", "photos", "source IN ('google_photos','upload','guest','shared')"
    )


def downgrade() -> None:
    op.drop_table("received_photos")
    op.drop_table("photo_share_items")
    op.drop_table("photo_shares")
    # Rows the narrower checks would refuse. Links go; photos stay, relabelled as coming
    # from someone else: some are diary photos now, and deleting them would empty entries.
    op.execute("DELETE FROM public_links WHERE kind = 'photo_share'")
    op.execute("UPDATE photos SET source = 'guest' WHERE source = 'shared'")
    op.drop_constraint("ck_public_links_kind", "public_links", type_="check")
    op.create_check_constraint(
        "ck_public_links_kind", "public_links", "kind IN ('wish_list','party','photo_request')"
    )
    op.drop_constraint("ck_photos_source", "photos", type_="check")
    op.create_check_constraint(
        "ck_photos_source", "photos", "source IN ('google_photos','upload','guest')"
    )
