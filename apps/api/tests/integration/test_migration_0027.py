"""Migration 0027: where a rule came from, and the name rule for diaries that qualify."""

from __future__ import annotations

import uuid

import pytest
import sqlalchemy as sa
from alembic.config import Config

from alembic import command

SCRATCH_DB = "migration_0027_test"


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


def _insert_diaries(url: str) -> dict[str, uuid.UUID]:
    """Diaries at revision 0026, keyed by what makes each one interesting."""
    cases = {
        # key: (subject_name, subject_relation, deleted, has_rule)
        "emma": ("Emma Rose", "child", False, False),
        "has_rule": ("Noah", "child", False, True),
        "unnamed": (None, "child", False, False),
        "blank": ("   ", "child", False, False),
        "one_letter": ("J", "child", False, False),
        "deleted": ("Ava", "child", True, False),
        "family": ("The  Lasses", "family", False, False),
        "read_only": ("Zoë Kim", "self", False, False),
        "punct": ("«Mia,", "child", False, False),
    }
    ids: dict[str, uuid.UUID] = {}
    engine = sa.create_engine(url)
    try:
        with engine.begin() as conn:
            user_id = uuid.uuid4()
            conn.execute(
                sa.text(
                    "INSERT INTO users (id, email, subscription_tier) VALUES (:id, :e, 'free')"
                ),
                {"id": user_id, "e": f"{user_id}@example.com"},
            )
            for key, (name, relation, deleted, has_rule) in cases.items():
                ids[key] = diary_id = uuid.uuid4()
                conn.execute(
                    sa.text(
                        "INSERT INTO diaries (id, owner_user_id, name, slug, timezone, "
                        "subject_name, subject_relation, tone_hint, deleted_at) "
                        "VALUES (:id, :u, 'D', :slug, 'UTC', :n, :r, 'warm', "
                        "CASE WHEN :del THEN now() END)"
                    ),
                    {
                        "id": diary_id, "u": user_id, "slug": key, "n": name,
                        "r": relation, "del": deleted,
                    },
                )  # fmt: skip
                if has_rule:
                    conn.execute(
                        sa.text(
                            "INSERT INTO auto_creation_rules "
                            "(id, diary_id, name, enabled, condition, options) "
                            "VALUES (:id, :d, 'Mine', false, "
                            "CAST(:c AS jsonb), CAST(:o AS jsonb))"
                        ),
                        {
                            "id": uuid.uuid4(), "d": diary_id,
                            "c": '{"field": "title", "op": "contains", "value": "x"}',
                            "o": '{"recurring": "per_series", "multi_day": "spanning"}',
                        },
                    )  # fmt: skip
    finally:
        engine.dispose()
    return ids


def _rules(conn, diary_id):
    return conn.execute(
        sa.text(
            "SELECT name, enabled, condition, options, source, conditions_edited_at "
            "FROM auto_creation_rules WHERE diary_id = :d"
        ),
        {"d": diary_id},
    ).all()


def test_upgrade_makes_name_rules_for_qualifying_diaries(scratch_db_url):
    cfg = _alembic(scratch_db_url)
    command.upgrade(cfg, "0026")
    ids = _insert_diaries(scratch_db_url)
    command.upgrade(cfg, "0027")

    engine = sa.create_engine(scratch_db_url)
    try:
        with engine.begin() as conn:
            made = {}
            for key in ("emma", "family", "read_only", "punct"):
                rows = _rules(conn, ids[key])
                assert len(rows) == 1, key
                made[key] = rows[0]
            for key in ("unnamed", "blank", "one_letter", "deleted"):
                assert _rules(conn, ids[key]) == [], key

            words = {"emma": "Emma", "family": "The Lasses", "read_only": "Zoë", "punct": "Mia"}
            for key, word in words.items():
                row = made[key]
                assert row.name == f"Events that mention {word}"
                assert row.enabled is True
                assert row.source == "auto_name"
                assert row.conditions_edited_at is None
                assert row.condition == {
                    "op": "OR",
                    "children": [
                        {"field": "title", "op": "contains_word", "value": word},
                        {"field": "description", "op": "contains_word", "value": word},
                    ],
                }
                assert row.options == {"recurring": "per_instance", "multi_day": "per_day"}

            existing = _rules(conn, ids["has_rule"])
            assert len(existing) == 1
            assert existing[0].name == "Mine"
            assert existing[0].enabled is False
            assert existing[0].source == "user"
            assert existing[0].condition == {"field": "title", "op": "contains", "value": "x"}

            made_at = {
                r.id: r.name_rule_made_at
                for r in conn.execute(sa.text("SELECT id, name_rule_made_at FROM diaries"))
            }
            for key in ("emma", "family", "read_only", "punct", "has_rule"):
                assert made_at[ids[key]] is not None, key
            for key in ("unnamed", "blank", "one_letter", "deleted"):
                assert made_at[ids[key]] is None, key
    finally:
        engine.dispose()


def test_source_defaults_to_user_and_one_name_rule_per_diary(scratch_db_url):
    cfg = _alembic(scratch_db_url)
    command.upgrade(cfg, "0026")
    ids = _insert_diaries(scratch_db_url)
    command.upgrade(cfg, "0027")

    insert = sa.text(
        "INSERT INTO auto_creation_rules (id, diary_id, name, condition, options{col}) "
        "VALUES (:id, :d, 'R', '{{}}', '{{}}'{val})"
    )
    engine = sa.create_engine(scratch_db_url)
    try:
        with engine.begin() as conn:
            rid = uuid.uuid4()
            conn.execute(
                sa.text(str(insert).format(col="", val="")), {"id": rid, "d": ids["unnamed"]}
            )
            assert (
                conn.execute(
                    sa.text("SELECT source FROM auto_creation_rules WHERE id = :i"), {"i": rid}
                ).scalar_one()
                == "user"
            )
        with pytest.raises(sa.exc.IntegrityError):  # a second auto_name rule
            with engine.begin() as conn:
                conn.execute(
                    sa.text(str(insert).format(col=", source", val=", 'auto_name'")),
                    {"id": uuid.uuid4(), "d": ids["emma"]},
                )
        with pytest.raises(sa.exc.IntegrityError):  # unknown source
            with engine.begin() as conn:
                conn.execute(
                    sa.text(str(insert).format(col=", source", val=", 'bogus'")),
                    {"id": uuid.uuid4(), "d": ids["unnamed"]},
                )
    finally:
        engine.dispose()


def test_downgrade_removes_name_rules_and_upgrade_again_works(scratch_db_url):
    cfg = _alembic(scratch_db_url)
    command.upgrade(cfg, "0026")
    ids = _insert_diaries(scratch_db_url)
    command.upgrade(cfg, "0027")
    command.downgrade(cfg, "0026")

    engine = sa.create_engine(scratch_db_url)
    try:
        with engine.begin() as conn:
            assert _rules_old(conn, ids["emma"]) == []
            assert _rules_old(conn, ids["has_rule"]) == ["Mine"]
        cols = {c["name"] for c in sa.inspect(engine).get_columns("auto_creation_rules")}
        assert "source" not in cols
        diary_cols = {c["name"] for c in sa.inspect(engine).get_columns("diaries")}
        assert "name_rule_made_at" not in diary_cols
    finally:
        engine.dispose()
    command.upgrade(cfg, "head")


def _rules_old(conn, diary_id):
    return [
        r.name
        for r in conn.execute(
            sa.text("SELECT name FROM auto_creation_rules WHERE diary_id = :d"), {"d": diary_id}
        )
    ]
