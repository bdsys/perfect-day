"""Migration 0087: up, down and up again. Down keeps the comments and drops the replies: the
release before would show them, but there they would stand under nothing."""

from __future__ import annotations

import sqlalchemy as sa
from alembic.config import Config

from alembic import command
from tests.integration.test_migration_0069 import scratch_db_url  # noqa: F401 - a fixture


def test_up_down_and_up_again(scratch_db_url):  # noqa: F811
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", scratch_db_url)
    engine = sa.create_engine(scratch_db_url)
    for revision, there in (("0087", True), ("0086", False), ("0087", True)):
        (command.upgrade if there else command.downgrade)(cfg, revision)
        look = sa.inspect(engine)
        assert look.has_table("comment_reactions") is there
        columns = {c["name"] for c in look.get_columns("entry_comments")}
        assert ("reply_to_id" in columns) is there
        with engine.connect() as db:
            made = db.scalar(sa.text("select to_regproc('taken_back_comment_reaction')"))
        assert (made is not None) is there
    engine.dispose()
