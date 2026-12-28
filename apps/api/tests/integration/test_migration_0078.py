"""Migration 0078: up, down and up again, with a tag taken off in between."""

from __future__ import annotations

import sqlalchemy as sa
from alembic.config import Config

from alembic import command
from tests.integration.test_migration_0069 import scratch_db_url  # noqa: F401 - a fixture


def test_up_down_and_up_again(scratch_db_url):  # noqa: F811
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", scratch_db_url)
    engine = sa.create_engine(scratch_db_url)
    command.upgrade(cfg, "0078")
    with engine.begin() as conn:
        conn.execute(sa.text("SELECT record_taken_back('entry_tag', gen_random_uuid(), true)"))
    command.downgrade(cfg, "0077")
    assert "entry_tags" not in sa.inspect(engine).get_table_names()
    left = "SELECT count(*) FROM taken_back_records WHERE subject = 'entry_tag'"
    with engine.connect() as conn:
        assert conn.scalar(sa.text(left)) == 0
    command.upgrade(cfg, "0078")
    engine.dispose()
