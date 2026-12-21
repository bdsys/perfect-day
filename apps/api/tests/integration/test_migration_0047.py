"""Migration 0047 (row 127): two new tables and two new users columns, and it goes back cleanly."""

from __future__ import annotations

import pytest
import sqlalchemy as sa
from alembic.config import Config

from alembic import command

SCRATCH_DB = "migration_0047_test"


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

    def present() -> tuple[bool, bool]:
        insp = sa.inspect(engine)
        tables = set(insp.get_table_names())
        users = {c["name"] for c in insp.get_columns("users")}
        return (
            {"email_outbox", "email_tokens"} <= tables,
            {"notify_roundup", "roundup_sent_at"} <= users,
        )

    command.upgrade(cfg, "0046")
    assert present() == (False, False)
    command.upgrade(cfg, "0047")
    assert present() == (True, True)
    command.downgrade(cfg, "0046")
    assert present() == (False, False)
    command.upgrade(cfg, "head")
    assert present() == (True, True)
    engine.dispose()
