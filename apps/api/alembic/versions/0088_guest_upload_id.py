"""Row 163: a guest's photo that is sent again after a cut-off is stored once.

guest_photos gains upload_id: the random id the guest's page makes for each picked photo and
repeats with every try. Additive: the release before doesn't read it, so rolling the app back
needs no downgrade.

Revision ID: 0088
Revises: 0087
Create Date: 2027-01-01
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0088"
down_revision = "0087"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("guest_photos", sa.Column("upload_id", postgresql.UUID(as_uuid=True)))
    op.create_index(
        "uq_guest_photos_sender_upload", "guest_photos", ["sender_id", "upload_id"], unique=True
    )


def downgrade() -> None:
    op.drop_index("uq_guest_photos_sender_upload", table_name="guest_photos")
    op.drop_column("guest_photos", "upload_id")
