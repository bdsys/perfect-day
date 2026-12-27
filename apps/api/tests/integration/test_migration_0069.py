"""Migration 0069: the list of deletions begins with what is known today, and goes back."""

from __future__ import annotations

import pytest
import sqlalchemy as sa
from alembic.config import Config

from alembic import command

SCRATCH_DB = "migration_0069_test"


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


BEFORE = [
    "INSERT INTO users (id, email) VALUES "
    "('00000000-0000-0000-0000-00000000000a', 'a@example.com')",
    "INSERT INTO users (id, email, deleted_at, hard_delete_after) VALUES "
    "('00000000-0000-0000-0000-00000000000b', 'b@example.com', now(), now() + interval '7 days')",
    "INSERT INTO diaries (id, owner_user_id, name, slug, timezone) VALUES "
    "('00000000-0000-0000-0000-0000000000d1', '00000000-0000-0000-0000-00000000000a', "
    "'D', 'd', 'UTC')",
    "INSERT INTO photos (id, user_id, s3_key, source, deleted_at) VALUES "
    "('00000000-0000-0000-0000-0000000000f1', '00000000-0000-0000-0000-00000000000a', "
    "'k', 'upload', now())",
    "INSERT INTO audit_log (id, action, target_type, target_id) VALUES "
    "(gen_random_uuid(), 'diary.hard_delete', 'diary', '00000000-0000-0000-0000-0000000000d9')",
]


def test_starts_with_what_is_known_records_from_then_on_and_goes_back(scratch_db_url):
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", scratch_db_url)
    engine = sa.create_engine(scratch_db_url)

    def rows() -> set[tuple[str, str, bool]]:
        with engine.connect() as conn:
            found = conn.execute(sa.text("SELECT subject, subject_id, gone FROM deletion_records"))
            return {(r.subject, str(r.subject_id)[-2:], r.gone) for r in found}

    def run(*statements: str) -> None:
        with engine.begin() as conn:
            for statement in statements:
                conn.execute(sa.text(statement))

    command.upgrade(cfg, "0064")
    run(*BEFORE)
    known = {("account", "0b", False), ("photo", "f1", False), ("diary", "d9", True)}

    command.upgrade(cfg, "0069")
    assert rows() == known
    run("DELETE FROM diaries")
    assert rows() == known | {("diary", "d1", True)}

    command.downgrade(cfg, "0064")
    assert "deletion_records" not in sa.inspect(engine).get_table_names()
    run("UPDATE users SET deleted_at = now()")  # no trigger is left behind

    command.upgrade(cfg, "head")
    assert ("account", "0a", False) in rows()
    engine.dispose()
