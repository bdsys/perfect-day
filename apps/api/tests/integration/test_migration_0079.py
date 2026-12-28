"""Migration 0079: up, down and up again."""

from __future__ import annotations

import sqlalchemy as sa
from alembic.config import Config

from alembic import command
from tests.integration.test_migration_0069 import scratch_db_url  # noqa: F401 - a fixture


def test_up_down_and_up_again(scratch_db_url):  # noqa: F811
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", scratch_db_url)
    engine = sa.create_engine(scratch_db_url)
    for revision, there in (("0079", True), ("0078", False), ("0079", True)):
        (command.upgrade if there else command.downgrade)(cfg, revision)
        assert ("friend_sends" in sa.inspect(engine).get_table_names()) is there
    engine.dispose()
