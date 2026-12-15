"""Row 89: an offline town list (GeoNames) so a photo's place can be named on the NUC.

`places` holds GeoNames cities1000 (about 130,000 towns), each with its map square
(`cell`, 0.1 degree) for the nearest-town lookup. `place_list_status` is one row: when
the list was loaded and the last failed refresh. `entries.location_far` marks a photo
place whose nearest town is more than 25 km away.

The previous release ignores all three, so rolling the app back needs no downgrade.

Revision ID: 0037
Revises: 0036
Create Date: 2026-12-15
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0037"
down_revision = "0036"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "places",
        sa.Column("geonameid", sa.Integer, primary_key=True, autoincrement=False),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("lat", sa.Float, nullable=False),
        sa.Column("lon", sa.Float, nullable=False),
        sa.Column("region", sa.Text, nullable=False),
        sa.Column("country_code", sa.String(2), nullable=False),
        sa.Column("population", sa.BigInteger, nullable=False),
        sa.Column("cell", sa.Integer, nullable=False),
    )
    op.create_index("ix_places_cell", "places", ["cell"])
    op.create_table(
        "place_list_status",
        sa.Column("id", sa.SmallInteger, primary_key=True, autoincrement=False),
        sa.Column("source_date", sa.Date),
        sa.Column("loaded_at", sa.DateTime(timezone=True)),
        sa.Column("row_count", sa.Integer),
        sa.Column("last_error", sa.Text),
        sa.Column("last_error_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("id = 1", name="ck_place_list_status_one_row"),
    )
    op.add_column(
        "entries",
        sa.Column("location_far", sa.Boolean, nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("entries", "location_far")
    op.drop_table("place_list_status")
    op.drop_index("ix_places_cell", table_name="places")
    op.drop_table("places")
