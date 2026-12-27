"""Migration 0072: the fingerprint column and its unique index, up, down and up again."""

from __future__ import annotations

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

from alembic import command
from tests.integration.test_migration_0050 import (  # noqa: F401 (scratch_db_url is a fixture)
    _alembic,
    scratch_db_url,
)


def test_up_down_up(scratch_db_url):  # noqa: F811
    from alembic.script import ScriptDirectory

    cfg = _alembic(scratch_db_url)
    before = ScriptDirectory.from_config(cfg).get_revision("0072").down_revision
    engine = sa.create_engine(scratch_db_url)

    def add(fingerprint: bytes | None = None, deleted: bool = False) -> None:
        with engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO photos (id, user_id, s3_key, source, fingerprint, deleted_at) "
                    "SELECT gen_random_uuid(), id, gen_random_uuid()::text, 'upload', :print, "
                    "CASE WHEN :deleted THEN now() END FROM users"
                ),
                {"print": fingerprint, "deleted": deleted},
            )

    try:
        command.upgrade(cfg, before)
        with engine.begin() as conn:
            conn.execute(
                sa.text("INSERT INTO users (id, email) VALUES (gen_random_uuid(), 'a@example.com')")
            )
        for _ in range(2):
            command.upgrade(cfg, "0072")
            add()
            add()  # any number of photos without one
            add(b"same", deleted=True)
            add(b"same")
            with pytest.raises(IntegrityError):
                add(b"same")
            command.downgrade(cfg, before)
        columns = {c["name"] for c in sa.inspect(engine).get_columns("photos")}
        assert "fingerprint" not in columns
        with engine.connect() as conn:
            assert conn.scalar(sa.text("SELECT count(*) FROM photos")) == 8
    finally:
        engine.dispose()
