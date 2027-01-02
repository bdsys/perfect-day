"""Migration 0089: up, down (with an email of the new kind waiting) and up again."""

from __future__ import annotations

import sqlalchemy as sa
from alembic.config import Config

from alembic import command
from tests.integration.test_migration_0069 import scratch_db_url  # noqa: F401 - a fixture

KINDS = "select pg_get_constraintdef(oid) from pg_constraint where conname = 'ck_email_outbox_kind'"
USER = "INSERT INTO users (id, email) VALUES (gen_random_uuid(), 'a@example.com')"
EMAIL = (
    "INSERT INTO email_outbox (id, user_id, to_address, kind, subject)"
    " SELECT gen_random_uuid(), id, email, 'self_share', 'x' FROM users"
)


def test_up_down_and_up_again(scratch_db_url):  # noqa: F811
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", scratch_db_url)
    engine = sa.create_engine(scratch_db_url)
    for revision, there in (("0089", True), ("0088", False), ("0089", True)):
        (command.upgrade if there else command.downgrade)(cfg, revision)
        found = sa.inspect(engine)
        assert found.has_table("entry_self_shares") is there
        assert ("notify_self_share" in {c["name"] for c in found.get_columns("users")}) is there
        with engine.begin() as db:
            check = db.scalar(sa.text(KINDS))
            assert ("self_share" in check) is there and "data_downloaded" in check
            if there and not db.scalar(sa.text("SELECT count(*) FROM users")):
                db.execute(sa.text(USER))
                db.execute(sa.text(EMAIL))
                assert db.scalar(sa.text("SELECT notify_self_share FROM users")) is True
    engine.dispose()
