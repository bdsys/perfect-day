"""Migration 0026: invitation question, choice and poll answer tables."""

from __future__ import annotations

import uuid

import pytest
import sqlalchemy as sa
from alembic.config import Config

from alembic import command

SCRATCH_DB = "migration_0026_test"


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
            user_id, diary_id, party_id, rsvp_id, q_id, c_id = (uuid.uuid4() for _ in range(6))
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
                    "INSERT INTO parties (id, diary_id, title, party_date, start_time, "
                    "no_gifts, status) VALUES (:id, :d, 'P', '2026-12-14', '10:00', false, 'draft')"
                ),
                {"id": party_id, "d": diary_id},
            )
            conn.execute(
                sa.text(
                    "INSERT INTO party_rsvps (id, party_id, name, answer, adults, children) "
                    "VALUES (:id, :p, 'Gran', 'yes', 1, 0)"
                ),
                {"id": rsvp_id, "p": party_id},
            )
            conn.execute(
                sa.text(
                    "INSERT INTO party_questions (id, party_id, position, prompt, kind) "
                    "VALUES (:id, :p, 0, 'Q?', 'one')"
                ),
                {"id": q_id, "p": party_id},
            )
            conn.execute(
                sa.text(
                    "INSERT INTO party_question_choices (id, question_id, position, label) "
                    "VALUES (:id, :q, 0, 'A')"
                ),
                {"id": c_id, "q": q_id},
            )
            conn.execute(
                sa.text(
                    "INSERT INTO party_poll_answers (id, rsvp_id, question_id, choice_id) "
                    "VALUES (:id, :r, :q, :c)"
                ),
                {"id": uuid.uuid4(), "r": rsvp_id, "q": q_id, "c": c_id},
            )
    finally:
        engine.dispose()


def test_upgrade_creates_poll_tables_and_downgrade_is_clean(scratch_db_url):
    cfg = _alembic(scratch_db_url)
    command.upgrade(cfg, "0026")
    engine = sa.create_engine(scratch_db_url)
    try:
        insp = sa.inspect(engine)
        assert {c["name"] for c in insp.get_columns("party_questions")} >= {
            "id", "party_id", "position", "prompt", "kind", "created_at", "updated_at",
        }  # fmt: skip
        assert {c["name"] for c in insp.get_columns("party_question_choices")} >= {
            "id", "question_id", "position", "label",
        }  # fmt: skip
        assert {c["name"] for c in insp.get_columns("party_poll_answers")} >= {
            "id", "rsvp_id", "question_id", "choice_id", "text",
        }  # fmt: skip
        assert {i["name"] for i in insp.get_indexes("party_poll_answers")} >= {
            "uq_party_poll_answers_choice", "uq_party_poll_answers_text",
            "ix_party_poll_answers_rsvp_id", "ix_party_poll_answers_question_id",
        }  # fmt: skip
    finally:
        engine.dispose()

    _insert_one_of_each(scratch_db_url)

    command.downgrade(cfg, "0025")
    engine = sa.create_engine(scratch_db_url)
    try:
        assert not set(sa.inspect(engine).get_table_names()) & {
            "party_questions", "party_question_choices", "party_poll_answers",
        }  # fmt: skip
    finally:
        engine.dispose()
    command.upgrade(cfg, "head")
