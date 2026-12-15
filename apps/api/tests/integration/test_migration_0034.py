"""Migration 0034: `parties.address` (row 107), nullable, so invitations made before keep
their one place line and the previous release runs on the new schema."""

from __future__ import annotations

import pytest
import sqlalchemy as sa
from alembic.config import Config

from alembic import command

SCRATCH_DB = "migration_0034_test"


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


def _address_column(url: str) -> dict | None:
    engine = sa.create_engine(url)
    try:
        cols = {c["name"]: c for c in sa.inspect(engine).get_columns("parties")}
        return cols.get("address")
    finally:
        engine.dispose()


def test_upgrade_adds_a_nullable_address_and_downgrade_drops_it(scratch_db_url):
    cfg = _alembic(scratch_db_url)
    command.upgrade(cfg, "0033")
    assert _address_column(scratch_db_url) is None
    command.upgrade(cfg, "0034")
    col = _address_column(scratch_db_url)
    assert col is not None
    assert col["nullable"] is True
    assert col["type"].length == 300
    command.downgrade(cfg, "0033")
    assert _address_column(scratch_db_url) is None
