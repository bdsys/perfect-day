"""Migration 0033 (row 100): diary_draft_views and entries.created_by_user_id.

Upgrade adds both, downgrade removes both, and the models declare what the migration builds.
"""

from __future__ import annotations

import pytest
import sqlalchemy as sa
from alembic.config import Config

from alembic import command

SCRATCH_DB = "migration_0033_test"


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


def _shape(url: str) -> dict:
    engine = sa.create_engine(url)
    try:
        insp = sa.inspect(engine)
        out: dict = {"table": insp.has_table("diary_draft_views")}
        cols = {c["name"]: c for c in insp.get_columns("entries")}
        out["column"] = "created_by_user_id" in cols
        out["asked"] = "ai_requested_by_user_id" in cols
        if out["column"]:
            out["nullable"] = cols["created_by_user_id"]["nullable"]
            fks = [
                fk
                for fk in insp.get_foreign_keys("entries")
                if fk["constrained_columns"] == ["created_by_user_id"]
            ]
            out["on_delete"] = fks[0]["options"].get("ondelete") if fks else None
        if out["table"]:
            out["pk"] = sorted(insp.get_pk_constraint("diary_draft_views")["constrained_columns"])
            out["fks"] = sorted(
                (fk["referred_table"], fk["options"].get("ondelete"))
                for fk in insp.get_foreign_keys("diary_draft_views")
            )
        return out
    finally:
        engine.dispose()


def test_upgrade_adds_and_downgrade_removes(scratch_db_url):
    cfg = _alembic(scratch_db_url)
    command.upgrade(cfg, "0032")
    assert _shape(scratch_db_url) == {"table": False, "column": False, "asked": False}
    command.upgrade(cfg, "0033")
    assert _shape(scratch_db_url) == {
        "table": True,
        "column": True,
        "asked": True,
        "nullable": True,
        "on_delete": "SET NULL",
        "pk": ["diary_id", "user_id"],
        "fks": [("diaries", "CASCADE"), ("users", "CASCADE")],
    }
    command.downgrade(cfg, "0032")
    assert _shape(scratch_db_url) == {"table": False, "column": False, "asked": False}


def test_models_declare_the_same_indexes():
    from app.models import DiaryDraftView, Entry

    names = {ix.name for model in (DiaryDraftView, Entry) for ix in model.__table__.indexes}
    assert {
        "ix_diary_draft_views_diary_id",
        "ix_entries_created_by_user_id",
        "ix_entries_ai_requested_by_user_id",
    } <= names
