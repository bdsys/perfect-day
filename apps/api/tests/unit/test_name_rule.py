"""The word a diary's name rule looks for."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from app.services.name_rule import name_rule_word

MIGRATION = Path(__file__).resolve().parents[2] / "alembic" / "versions" / "0027_name_rule.py"

NAMES = [
    ("Emma Rose", "child", "Emma"),
    (" emma ", "self", "emma"),
    ("Emma,", "child", "Emma"),
    ("The  Lasses", "family", "The Lasses"),
    (" The\tLasses! ", "family", "The Lasses"),
    ("J", "child", None),
    ("J Smith", "child", None),
    ("J Smith", "family", "J Smith"),
    ("", "child", None),
    ("   ", "family", None),
    (None, "child", None),
    (None, "family", None),
    ("123 Emma", "child", None),
    ("O'Neil", "other_person", "O'Neil"),
    ("Anne-Marie Kim", "child", "Anne-Marie"),
    ("A.J.", "child", "A.J"),
    ("(Mia) Kim", "child", "Mia"),
    ("«Mia,", "child", "Mia"),
    ("Emma2", "child", "Emma"),
    ("Zoë", "child", "Zoë"),
    ("Zoë Kim", "child", "Zoë"),  # e plus a combining mark becomes one letter
    ("李明", "child", "李明"),
    ("李", "child", None),
    (" Emma Rose", "child", "Emma"),
]


@pytest.mark.parametrize(("name", "relation", "word"), NAMES)
def test_name_rule_word(name, relation, word):
    assert name_rule_word(name, relation) == word


def test_migration_0027_picks_the_same_words():
    """The migration keeps its own copy, so diaries it handles get the same word."""
    spec = importlib.util.spec_from_file_location("m0027", MIGRATION)
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    for name, relation, _ in NAMES:
        assert migration._word(name, relation) == name_rule_word(name, relation), (name, relation)
