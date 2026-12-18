"""Migration 0044 (row 121): nullable columns and an index, so existing rows and the
previous release are untouched, and it goes back cleanly."""

from __future__ import annotations

import pytest
import sqlalchemy as sa
from alembic.config import Config

from alembic import command

SCRATCH_DB = "migration_0044_test"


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


def test_up_down_up(scratch_db_url):
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", scratch_db_url)
    engine = sa.create_engine(scratch_db_url)

    def shape() -> tuple[bool, bool, bool]:
        insp = sa.inspect(engine)
        perms = {c["name"]: c for c in insp.get_columns("diary_permissions")}
        entries = {c["name"]: c for c in insp.get_columns("entries")}
        for cols, name in ((perms, "entries_seen_at"), (entries, "published_by_user_id")):
            if name in cols:
                assert cols[name]["nullable"]
        return (
            "entries_seen_at" in perms,
            "published_by_user_id" in entries,
            "ix_entries_feed" in {i["name"] for i in insp.get_indexes("entries")},
        )

    try:
        command.upgrade(cfg, "0044")
        assert shape() == (True, True, True)
        command.downgrade(cfg, "0043")
        assert shape() == (False, False, False)
        command.upgrade(cfg, "0044")
        assert shape() == (True, True, True)
    finally:
        engine.dispose()
