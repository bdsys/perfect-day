"""Migration 0030: photo shares, their items, and received photos (tracker row 72)."""

from __future__ import annotations

import uuid

import pytest
import sqlalchemy as sa
from alembic.config import Config

from alembic import command

SCRATCH_DB = "migration_0030_test"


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


def _insert_one_of_each(url: str) -> None:
    engine = sa.create_engine(url)
    try:
        with engine.begin() as conn:
            user_id, diary_id, share_id, photo_id = (uuid.uuid4() for _ in range(4))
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
                    "INSERT INTO photos (id, user_id, s3_key, source) "
                    "VALUES (:id, :u, :k, 'shared')"
                ),
                {"id": photo_id, "u": user_id, "k": f"k/{photo_id}"},
            )
            entry_id = uuid.uuid4()
            conn.execute(
                sa.text(
                    "INSERT INTO entries (id, diary_id, entry_date, status, created_by) "
                    "VALUES (:id, :d, '2026-12-04', 'draft', 'manual')"
                ),
                {"id": entry_id, "d": diary_id},
            )
            conn.execute(
                sa.text("INSERT INTO entry_photos (entry_id, photo_id) VALUES (:e, :p)"),
                {"e": entry_id, "p": photo_id},
            )
            conn.execute(
                sa.text(
                    "INSERT INTO photo_shares (id, diary_id, created_by_user_id, expires_at) "
                    "VALUES (:id, :d, :u, now() + interval '7 days')"
                ),
                {"id": share_id, "d": diary_id, "u": user_id},
            )
            conn.execute(
                sa.text(
                    "INSERT INTO photo_share_items (share_id, position, photo_id) "
                    "VALUES (:s, 0, :p)"
                ),
                {"s": share_id, "p": photo_id},
            )
            conn.execute(
                sa.text(
                    "INSERT INTO public_links (id, diary_id, kind, target_id, token_hash, "
                    "token_encrypted) VALUES (:id, :d, 'photo_share', :t, :h, '\\x00')"
                ),
                {"id": uuid.uuid4(), "d": diary_id, "t": share_id, "h": str(share_id)},
            )
            conn.execute(
                sa.text(
                    "INSERT INTO received_photos (id, user_id, share_id, source_photo_id, "
                    "photo_id, from_name, status) VALUES (:id, :u, :s, :p, :p, 'Sam', 'ready')"
                ),
                {"id": uuid.uuid4(), "u": user_id, "s": share_id, "p": photo_id},
            )
    finally:
        engine.dispose()


def test_upgrade_creates_share_tables_and_downgrade_is_clean(scratch_db_url):
    cfg = _alembic(scratch_db_url)
    command.upgrade(cfg, "0030")
    engine = sa.create_engine(scratch_db_url)
    try:
        insp = sa.inspect(engine)
        assert {c["name"] for c in insp.get_columns("photo_shares")} >= {
            "id", "diary_id", "entry_id", "created_by_user_id", "expires_at",
            "claimed_by_user_id", "claimed_at", "created_at", "updated_at",
        }  # fmt: skip
        assert {c["name"] for c in insp.get_columns("photo_share_items")} >= {
            "share_id", "position", "photo_id",
        }  # fmt: skip
        assert {c["name"] for c in insp.get_columns("received_photos")} >= {
            "id", "user_id", "share_id", "source_photo_id", "photo_id", "from_name",
            "status", "attempts", "received_at",
        }  # fmt: skip
        assert "ix_received_photos_user_id_status" in {
            i["name"] for i in insp.get_indexes("received_photos")
        }
    finally:
        engine.dispose()

    _insert_one_of_each(scratch_db_url)

    command.downgrade(cfg, "0029")
    engine = sa.create_engine(scratch_db_url)
    try:
        assert not set(sa.inspect(engine).get_table_names()) & {
            "photo_shares", "photo_share_items", "received_photos",
        }  # fmt: skip
        with engine.connect() as conn:
            kinds = conn.execute(
                sa.text("SELECT count(*) FROM public_links WHERE kind = 'photo_share'")
            ).scalar_one()
            sources = conn.execute(
                sa.text("SELECT source, count(*) FROM photos GROUP BY source")
            ).all()
            attached = conn.execute(sa.text("SELECT count(*) FROM entry_photos")).scalar_one()
        # A rollback keeps every photo, diary photos made from a box included.
        assert (kinds, [tuple(r) for r in sources], attached) == (0, [("guest", 1)], 1)
    finally:
        engine.dispose()
    command.upgrade(cfg, "head")
