"""Migration 0032: indexes on the photo-share foreign keys (PR #118's deferred minor).

Postgres does not index a foreign key's own column, so deleting a photo or an entry
scanned these tables in full to apply ON DELETE SET NULL / CASCADE.
"""

from __future__ import annotations

import pytest
import sqlalchemy as sa
from alembic.config import Config

from alembic import command

SCRATCH_DB = "migration_0032_test"
INDEXES = {
    "ix_received_photos_photo_id": ("received_photos", "photo_id"),
    "ix_received_photos_source_photo_id": ("received_photos", "source_photo_id"),
    "ix_photo_share_items_photo_id": ("photo_share_items", "photo_id"),
    "ix_photo_shares_entry_id": ("photo_shares", "entry_id"),
}


@pytest.fixture
def scratch_db_url(db_url_sync):
    admin = sa.create_engine(db_url_sync, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(sa.text(f"DROP DATABASE IF EXISTS {SCRATCH_DB}"))
        conn.execute(sa.text(f"CREATE DATABASE {SCRATCH_DB}"))
    yield db_url_sync.rsplit("/", 1)[0] + f"/{SCRATCH_DB}"
    with admin.connect() as conn:
        conn.execute(sa.text(f"DROP DATABASE IF EXISTS {SCRATCH_DB} WITH (FORCE)"))
    admin.dispose()


def _alembic(url: str) -> Config:
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", url)
    return cfg


def _indexes(url: str) -> dict[str, tuple[str, str]]:
    engine = sa.create_engine(url)
    try:
        insp = sa.inspect(engine)
        found = {}
        for table in {t for t, _ in INDEXES.values()}:
            for ix in insp.get_indexes(table):
                if ix["name"] in INDEXES:
                    found[ix["name"]] = (table, ix["column_names"][0])
        return found
    finally:
        engine.dispose()


def test_upgrade_adds_the_indexes_and_downgrade_removes_them(scratch_db_url):
    cfg = _alembic(scratch_db_url)
    command.upgrade(cfg, "0031")
    assert _indexes(scratch_db_url) == {}
    command.upgrade(cfg, "0032")
    assert _indexes(scratch_db_url) == INDEXES
    command.downgrade(cfg, "0031")
    assert _indexes(scratch_db_url) == {}


def test_models_declare_the_same_indexes():
    from app.models import PhotoShare, PhotoShareItem, ReceivedPhoto

    declared = {
        ix.name: (model.__tablename__, next(iter(ix.columns)).name)
        for model in (PhotoShare, PhotoShareItem, ReceivedPhoto)
        for ix in model.__table__.indexes
        if ix.name in INDEXES
    }
    assert declared == INDEXES
