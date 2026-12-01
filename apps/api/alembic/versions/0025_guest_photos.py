"""photo_requests, guest_photo_senders, guest_photos; kind and source CHECKs widened

Revision ID: 0025
Revises: 0024
Create Date: 2026-12-01
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0025"
down_revision = "0024"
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


def _uuid_fk(name: str, target: str, ondelete: str, nullable: bool) -> sa.Column:
    return sa.Column(
        name,
        postgresql.UUID(as_uuid=True),
        sa.ForeignKey(target, ondelete=ondelete),
        nullable=nullable,
    )


def upgrade() -> None:
    op.drop_constraint("ck_public_links_kind", "public_links", type_="check")
    op.create_check_constraint(
        "ck_public_links_kind",
        "public_links",
        "kind IN ('wish_list','party','photo_request')",
    )
    op.drop_constraint("ck_photos_source", "photos", type_="check")
    op.create_check_constraint(
        "ck_photos_source", "photos", "source IN ('google_photos','upload','guest')"
    )

    op.create_table(
        "photo_requests",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        _uuid_fk("diary_id", "diaries.id", "CASCADE", False),
        sa.Column("day", sa.Date(), nullable=False),
        _uuid_fk("created_by_user_id", "users.id", "SET NULL", True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        *_ts(),
    )
    op.create_index("ix_photo_requests_diary_id", "photo_requests", ["diary_id"])

    op.create_table(
        "guest_photo_senders",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        _uuid_fk("diary_id", "diaries.id", "CASCADE", False),
        _uuid_fk("party_id", "parties.id", "SET NULL", True),
        _uuid_fk("photo_request_id", "photo_requests.id", "SET NULL", True),
        sa.Column("source_kind", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("secret_hash", sa.Text(), nullable=False, unique=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint(
            "source_kind IN ('party','photo_request')", name="ck_guest_photo_senders_source_kind"
        ),
        sa.CheckConstraint(
            "party_id IS NULL OR photo_request_id IS NULL", name="ck_guest_photo_senders_one_source"
        ),
    )

    op.create_index("ix_guest_photo_senders_party_id", "guest_photo_senders", ["party_id"])
    op.create_index(
        "ix_guest_photo_senders_photo_request_id", "guest_photo_senders", ["photo_request_id"]
    )

    op.create_table(
        "guest_photos",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        _uuid_fk("diary_id", "diaries.id", "CASCADE", False),
        _uuid_fk("sender_id", "guest_photo_senders.id", "CASCADE", False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("upload_s3_key", sa.Text(), nullable=True),
        sa.Column("s3_key", sa.Text(), nullable=True),
        sa.Column("thumbnail_s3_key", sa.Text(), nullable=True),
        sa.Column("dek_ciphertext", sa.LargeBinary(), nullable=False),
        sa.Column("bytes", sa.BigInteger(), nullable=True),
        sa.Column("taken_at", sa.DateTime(timezone=True), nullable=True),
        _uuid_fk("photo_id", "photos.id", "SET NULL", True),
        sa.Column("added_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        *_ts(),
        sa.CheckConstraint(
            "status IN ('processing','ready','failed','added')", name="ck_guest_photos_status"
        ),
    )
    op.create_index("ix_guest_photos_diary_id_status", "guest_photos", ["diary_id", "status"])
    op.create_index("ix_guest_photos_sender_id", "guest_photos", ["sender_id"])


def downgrade() -> None:
    op.drop_table("guest_photos")
    op.drop_table("guest_photo_senders")
    op.drop_table("photo_requests")
    op.execute("DELETE FROM public_links WHERE kind = 'photo_request'")
    op.drop_constraint("ck_public_links_kind", "public_links", type_="check")
    op.create_check_constraint(
        "ck_public_links_kind", "public_links", "kind IN ('wish_list','party')"
    )
    # A guest photo that became a diary photo is a normal upload once the source goes.
    op.execute("UPDATE photos SET source = 'upload' WHERE source = 'guest'")
    op.drop_constraint("ck_photos_source", "photos", type_="check")
    op.create_check_constraint("ck_photos_source", "photos", "source IN ('google_photos','upload')")
