"""Indexes on the photo-share foreign keys (PR #118's deferred minor).

Postgres does not index a foreign key's own column, so deleting a photo or an entry
scanned received_photos, photo_share_items and photo_shares in full to apply ON DELETE.
The tables are small today; plain CREATE INDEX takes a short lock. The previous release
never needs these, so this is safe to roll back past.

Revision ID: 0032
Revises: 0031
Create Date: 2026-12-05
"""

from __future__ import annotations

from alembic import op

revision = "0032"
down_revision = "0031"
branch_labels = None
depends_on = None

INDEXES = (
    ("ix_received_photos_photo_id", "received_photos", "photo_id"),
    ("ix_received_photos_source_photo_id", "received_photos", "source_photo_id"),
    ("ix_photo_share_items_photo_id", "photo_share_items", "photo_id"),
    ("ix_photo_shares_entry_id", "photo_shares", "entry_id"),
)


def upgrade() -> None:
    for name, table, column in INDEXES:
        op.create_index(name, table, [column])


def downgrade() -> None:
    for name, table, _ in INDEXES:
        op.drop_index(name, table_name=table)
