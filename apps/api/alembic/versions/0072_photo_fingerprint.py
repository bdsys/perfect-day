"""A keyed fingerprint of each uploaded photo, to skip one the person already has.

Design: docs/superpowers/specs/2026-12-27-skip-photos-you-have-design.md. Photos from before
have none and stay as they are, duplicates included. The unique index leaves deleted photos
out, so a file someone deleted can be uploaded again.

Rolling the app back needs no downgrade: the previous release ignores the column. A downgrade
throws the fingerprints away.

Revision ID: 0072
Revises: 0058
Create Date: 2026-12-27
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0072"
down_revision = "0058"
branch_labels = None
depends_on = None

INDEX = "ux_photos_user_fingerprint"


def upgrade() -> None:
    op.add_column("photos", sa.Column("fingerprint", sa.LargeBinary(), nullable=True))
    op.create_index(
        INDEX,
        "photos",
        ["user_id", "fingerprint"],
        unique=True,
        postgresql_where=sa.text("fingerprint IS NOT NULL AND deleted_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index(INDEX, table_name="photos")
    op.drop_column("photos", "fingerprint")
