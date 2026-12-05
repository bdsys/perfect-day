"""Migration 0031: the admin_status table (tracker row 62)."""

from __future__ import annotations

import pytest
import sqlalchemy as sa
from alembic.config import Config

from alembic import command

SCRATCH_DB = "migration_0031_test"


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


def test_upgrade_creates_admin_status_and_downgrade_drops_it(scratch_db_url) -> None:
    cfg = _alembic(scratch_db_url)
    command.upgrade(cfg, "0031")
    engine = sa.create_engine(scratch_db_url)
    try:
        with engine.begin() as conn:
            conn.execute(
                sa.text("INSERT INTO admin_status (key, value) VALUES ('k', '{\"a\": 1}')")
            )
            row = conn.execute(sa.text("SELECT value, updated_at FROM admin_status")).one()
            assert row.value == {"a": 1}
            assert row.updated_at is not None
        command.downgrade(cfg, "0030")
        with engine.connect() as conn:
            assert not sa.inspect(conn).has_table("admin_status")
    finally:
        engine.dispose()
