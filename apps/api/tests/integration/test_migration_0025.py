"""Migration 0025: guest photo tables and the widened link kind and photo source."""

from __future__ import annotations

import uuid

import pytest
import sqlalchemy as sa
from alembic.config import Config

from alembic import command

SCRATCH_DB = "migration_0025_test"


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


def _insert_link(url: str, kind: str) -> None:
    engine = sa.create_engine(url)
    try:
        with engine.begin() as conn:
            user_id, diary_id = uuid.uuid4(), uuid.uuid4()
            conn.execute(
                sa.text(
                    "INSERT INTO users (id, email, subscription_tier) VALUES (:id, :e, 'free')"
                ),
                {"id": user_id, "e": f"{user_id}@example.com"},
            )
            conn.execute(
                sa.text(
                    "INSERT INTO diaries (id, owner_user_id, name, slug, timezone, "
                    "subject_relation, tone_hint) "
                    "VALUES (:id, :u, 'D', 'd', 'UTC', 'self', 'warm')"
                ),
                {"id": diary_id, "u": user_id},
            )
            conn.execute(
                sa.text(
                    "INSERT INTO public_links (id, diary_id, kind, target_id, token_hash, "
                    "token_encrypted) VALUES (:id, :d, :k, :t, :h, :x)"
                ),
                {
                    "id": uuid.uuid4(),
                    "d": diary_id,
                    "k": kind,
                    "t": uuid.uuid4(),
                    "h": uuid.uuid4().hex,
                    "x": b"x",
                },
            )
    finally:
        engine.dispose()


def test_upgrade_creates_guest_tables_and_downgrade_is_clean(scratch_db_url):
    cfg = _alembic(scratch_db_url)
    command.upgrade(cfg, "0025")
    engine = sa.create_engine(scratch_db_url)
    try:
        insp = sa.inspect(engine)
        assert {c["name"] for c in insp.get_columns("photo_requests")} >= {
            "id", "diary_id", "day", "created_by_user_id", "expires_at", "created_at",
            "updated_at",
        }  # fmt: skip
        assert {c["name"] for c in insp.get_columns("guest_photo_senders")} >= {
            "id", "diary_id", "party_id", "photo_request_id", "source_kind", "name",
            "secret_hash", "created_at",
        }  # fmt: skip
        assert {c["name"] for c in insp.get_columns("guest_photos")} >= {
            "id", "diary_id", "sender_id", "status", "upload_s3_key", "s3_key",
            "thumbnail_s3_key", "dek_ciphertext", "bytes", "taken_at", "photo_id",
            "added_at", "created_at", "updated_at",
        }  # fmt: skip
        assert {i["name"] for i in insp.get_indexes("guest_photo_senders")} >= {
            "ix_guest_photo_senders_party_id", "ix_guest_photo_senders_photo_request_id",
        }  # fmt: skip
        assert {i["name"] for i in insp.get_indexes("guest_photos")} >= {
            "ix_guest_photos_diary_id_status", "ix_guest_photos_sender_id",
        }  # fmt: skip
    finally:
        engine.dispose()

    _insert_link(scratch_db_url, "photo_request")  # the widened check accepts it

    command.downgrade(cfg, "0024")
    engine = sa.create_engine(scratch_db_url)
    try:
        assert not set(sa.inspect(engine).get_table_names()) & {
            "photo_requests", "guest_photo_senders", "guest_photos",
        }  # fmt: skip
        with engine.connect() as conn:
            left = conn.execute(sa.text("SELECT count(*) FROM public_links")).scalar_one()
        assert left == 0
    finally:
        engine.dispose()
    command.upgrade(cfg, "head")
