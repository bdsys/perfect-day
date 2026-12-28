"""Migration 0075: who deleted an account, and in its record; and back."""

from __future__ import annotations

import pytest
import sqlalchemy as sa
from alembic.config import Config

from alembic import command

SCRATCH_DB = "migration_0075_test"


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

    def run(statement: str) -> None:
        with engine.begin() as conn:
            conn.execute(sa.text(statement))

    def rows(query: str) -> list[tuple]:
        with engine.connect() as conn:
            return [tuple(r) for r in conn.execute(sa.text(query))]

    command.upgrade(cfg, "0075")
    command.downgrade(cfg, "0074")
    # As the panel left an account until now. Its trigger still works after the downgrade.
    run("INSERT INTO users (id, email) VALUES (gen_random_uuid(), 'old@example.com')")
    run("UPDATE users SET deleted_at = '2026-12-23 12:00+00'")
    assert rows("SELECT subject, gone FROM deletion_records") == [("account", False)]

    command.upgrade(cfg, "0075")
    assert rows("SELECT hard_delete_after, deleted_by_admin FROM users") == [(None, False)]
    assert rows("SELECT by_admin FROM deletion_records") == [(None,)]
    run("UPDATE users SET hard_delete_after = '2027-01-05 12:00+00', deleted_by_admin = true")
    assert rows("SELECT by_admin FROM deletion_records ORDER BY seq") == [(None,), (True,)]
    engine.dispose()
