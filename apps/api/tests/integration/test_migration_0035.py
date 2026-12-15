"""Migration 0035: `ai_calls` (row 109), with the drafts made before it copied in as estimates."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
import sqlalchemy as sa
from alembic.config import Config

from alembic import command

SCRATCH_DB = "migration_0035_test"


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


def _seed(url: str) -> uuid.UUID:
    """A diary with one entry and five draft runs: Opus answered, Opus never answered, the
    local gateway, a model with no known price, and Opus under a dated id."""
    user_id, diary_id, entry_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    engine = sa.create_engine(url)
    with engine.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO users (id, email, subscription_tier) VALUES (:id, :e, 'free')"),
            {"id": user_id, "e": f"{user_id}@example.com"},
        )
        conn.execute(
            sa.text(
                "INSERT INTO diaries (id, owner_user_id, name, slug, timezone, "
                "subject_relation, tone_hint) VALUES (:id, :u, 'D', 'd', 'UTC', 'self', 'warm')"
            ),
            {"id": diary_id, "u": user_id},
        )
        conn.execute(
            sa.text(
                "INSERT INTO entries (id, diary_id, entry_date, status, created_by) "
                "VALUES (:id, :d, '2026-12-04', 'draft', 'manual')"
            ),
            {"id": entry_id, "d": diary_id},
        )
        for model, tin, tout, status in [
            ("claude-opus-5-5", 560, 375, "success"),
            ("claude-opus-5-5", None, None, "failed"),
            ("gateway:qwen3-8b", 900, 400, "success"),
            ("gemini-2.5-flash", 500, 300, "success"),
            # A dated id, as the API may name the model that answered.
            ("claude-opus-5-5-20261101", 560, 375, "success"),
        ]:
            conn.execute(
                sa.text(
                    "INSERT INTO llm_generations (id, entry_id, model, prompt_hash, input_tokens, "
                    "output_tokens, latency_ms, status, mode) "
                    "VALUES (:id, :e, :m, 'h', :i, :o, 1200, :s, 'events')"
                ),
                {"id": uuid.uuid4(), "e": entry_id, "m": model, "i": tin, "o": tout, "s": status},
            )
    engine.dispose()
    return diary_id


def _calls(url: str) -> dict[tuple[str, str], tuple]:
    engine = sa.create_engine(url)
    try:
        with engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT model, outcome, provider, purpose, mode, cost_usd, estimated, "
                    "diary_id, latency_ms FROM ai_calls"
                )
            ).all()
        return {(r[0], r[1]): tuple(r[2:]) for r in rows}
    finally:
        engine.dispose()


def _has_table(url: str) -> bool:
    engine = sa.create_engine(url)
    try:
        return "ai_calls" in sa.inspect(engine).get_table_names()
    finally:
        engine.dispose()


def test_upgrade_copies_past_drafts_in_as_estimates_and_downgrade_drops_the_table(
    scratch_db_url,
):
    cfg = _alembic(scratch_db_url)
    command.upgrade(cfg, "0034")
    diary_id = _seed(scratch_db_url)

    command.upgrade(cfg, "0035")

    calls = _calls(scratch_db_url)
    assert len(calls) == 5
    assert calls[("claude-opus-5-5-20261101", "answered")][3] == Decimal("0.009740")
    # 560 × $4 + 375 × $20 per million.
    assert calls[("claude-opus-5-5", "answered")] == (
        "anthropic",
        "draft",
        "events",
        Decimal("0.009740"),
        True,
        diary_id,
        1200,
    )
    # No tokens: the call never answered, so nothing was billed.
    assert calls[("claude-opus-5-5", "error")][3] == Decimal("0")
    assert calls[("gateway:qwen3-8b", "answered")][:1] == ("gateway",)
    assert calls[("gateway:qwen3-8b", "answered")][3] == Decimal("0")
    # Never guessed: a model with no known price stays unpriced.
    assert calls[("gemini-2.5-flash", "answered")][0] == "gemini"
    assert calls[("gemini-2.5-flash", "answered")][3] is None

    command.downgrade(cfg, "0034")
    assert not _has_table(scratch_db_url)
