"""Migration 0088: up, down and up again."""

from __future__ import annotations

import sqlalchemy as sa
from alembic.config import Config

from alembic import command
from tests.integration.test_migration_0069 import scratch_db_url  # noqa: F401 - a fixture


def test_up_down_and_up_again(scratch_db_url):  # noqa: F811
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", scratch_db_url)
    engine = sa.create_engine(scratch_db_url)
    for revision, there in (("0088", True), ("0087", False), ("0088", True)):
        (command.upgrade if there else command.downgrade)(cfg, revision)
        found = sa.inspect(engine)
        columns = {c["name"] for c in found.get_columns("guest_photos")}
        unique = {i["name"] for i in found.get_indexes("guest_photos") if i["unique"]}
        assert ("upload_id" in columns) is there
        assert ("uq_guest_photos_sender_upload" in unique) is there
    engine.dispose()
