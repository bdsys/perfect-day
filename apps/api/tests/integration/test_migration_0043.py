"""Migration 0043: `user_avatars` (row 94), with each user's picture in use copied in."""

from __future__ import annotations

import uuid

import pytest
import sqlalchemy as sa
from alembic.config import Config

from alembic import command

SCRATCH_DB = "migration_0043_test"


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


def _alembic(url: str) -> Config:
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", url)
    return cfg


def test_upgrade_copies_pictures_in_use_and_downgrade_drops_the_table(scratch_db_url):
    cfg = _alembic(scratch_db_url)
    command.upgrade(cfg, "0042")
    with_photo, with_icon = uuid.uuid4(), uuid.uuid4()
    engine = sa.create_engine(scratch_db_url)
    try:
        with engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO users (id, email, subscription_tier, avatar_s3_key, "
                    "avatar_dek_ciphertext) VALUES (:id, :e, 'free', :k, :d)"
                ),
                {
                    "id": with_photo,
                    "e": "p@example.com",
                    "k": f"{with_photo}/avatar/a.jpg",
                    "d": b"wrapped",
                },
            )
            conn.execute(
                sa.text(
                    "INSERT INTO users (id, email, subscription_tier, avatar_icon) "
                    "VALUES (:id, :e, 'free', 'cat')"
                ),
                {"id": with_icon, "e": "i@example.com"},
            )

        command.upgrade(cfg, "0043")

        with engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT user_id, s3_key, dek_ciphertext, created_at, missing_since "
                    "FROM user_avatars"
                )
            ).all()
        assert len(rows) == 1
        assert rows[0][0] == with_photo
        assert rows[0][1] == f"{with_photo}/avatar/a.jpg"
        assert bytes(rows[0][2]) == b"wrapped"
        assert rows[0][3] is not None
        assert rows[0][4] is None

        command.downgrade(cfg, "0042")
        assert "user_avatars" not in sa.inspect(engine).get_table_names()
        with engine.connect() as conn:
            key = conn.execute(
                sa.text("SELECT avatar_s3_key FROM users WHERE id = :id"), {"id": with_photo}
            ).scalar_one()
        assert key == f"{with_photo}/avatar/a.jpg"
    finally:
        engine.dispose()
