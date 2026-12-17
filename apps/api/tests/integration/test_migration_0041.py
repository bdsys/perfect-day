"""Migration 0041: `log_rules` (row 117), seeded with the starting rules; downgrade drops it.
A scratch database: the shared test database's TRUNCATE users CASCADE empties log_rules
(its created_by refers to users)."""

from __future__ import annotations

import pytest
import sqlalchemy as sa
from alembic.config import Config

from alembic import command

SCRATCH_DB = "migration_0041_test"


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


def _rules(url: str) -> list[tuple] | None:
    engine = sa.create_engine(url)
    try:
        if not sa.inspect(engine).has_table("log_rules"):
            return None
        with engine.connect() as c:
            rows = c.execute(sa.text("SELECT action, service, contains, note FROM log_rules"))
            return sorted(tuple(r) for r in rows)
    finally:
        engine.dispose()


def test_upgrade_seeds_the_starting_rules_and_downgrade_drops_them(scratch_db_url):
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", scratch_db_url)
    command.upgrade(cfg, "0040")
    assert _rules(scratch_db_url) is None
    command.upgrade(cfg, "0041")
    rules = _rules(scratch_db_url)
    assert [(a, s, c) for a, s, c, _ in rules] == [
        ("drop", "nuc:kernel", "[UFW "),
        ("drop", "nuc:kernel", 'profile="/usr/sbin/cupsd"'),
        ("drop", "nuc:kernel", 'profile="who"'),
        ("quiet", "nuc:docker.service", "error unmounting container"),
        ("quiet", "nuc:docker.service", "is already in progress"),
        ("quiet", "nuc:docker.service", "reading from a closed fifo"),
    ]
    assert all(note for *_, note in rules)
    command.downgrade(cfg, "0040")
    assert _rules(scratch_db_url) is None
