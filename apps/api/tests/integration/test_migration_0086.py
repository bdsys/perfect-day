"""Migration 0086: up, down and up again."""

from __future__ import annotations

import sqlalchemy as sa
from alembic.config import Config

from alembic import command
from tests.integration.test_migration_0069 import scratch_db_url  # noqa: F401 - a fixture


def test_up_down_and_up_again(scratch_db_url):  # noqa: F811
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", scratch_db_url)
    engine = sa.create_engine(scratch_db_url)
    kinds = "select pg_get_constraintdef(oid) from pg_constraint where conname = :name"
    for revision, there in (("0086", True), ("0085", False), ("0086", True)):
        (command.upgrade if there else command.downgrade)(cfg, revision)
        with engine.connect() as db:
            check = db.scalar(sa.text(kinds), {"name": "ck_email_outbox_kind"})
        assert ("data_downloaded" in check) is there and "account_restore" in check
    engine.dispose()
