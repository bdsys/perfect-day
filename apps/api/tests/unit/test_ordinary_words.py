"""The list behind the word check: which words say nothing about a name (row 169)."""

import runpy
import shutil
from pathlib import Path

import pytest

from app.services import ordinary_words
from app.services.ordinary_words import LIST_FILE, is_ordinary


@pytest.mark.parametrize(
    "word", ["Morning", "adventure", "Splashing", "Didn't", "Didn’t", "Let's", "Yesterday’s"]
)
def test_an_ordinary_word(word: str) -> None:
    assert is_ordinary(word)


@pytest.mark.parametrize(
    "word",
    ["Grandma", "Uncle", "Cousins", "Coach", "Friends", "Mom’s", "Gran", "Pop", "Grampa"]
    + ["Twins", "Boyfriend", "Stepsisters", "Godchildren", "Grandkids", "Partner", "Rabbi"],
)
def test_a_person_is_not_ordinary(word: str) -> None:
    assert not is_ordinary(word)


@pytest.mark.parametrize(
    "word", ["Two", "Three", "Dozen", "Second", "Third", "Twelfth", "Half", "Couple", "Twice"]
)
def test_a_number_is_not_ordinary(word: str) -> None:
    assert not is_ordinary(word)


@pytest.mark.parametrize("word", ["Grace", "Rose", "Will", "River", "Willow", "Gunner", "Verity"])
def test_a_word_that_is_also_a_name_is_not_ordinary(word: str) -> None:
    assert not is_ordinary(word)


@pytest.mark.parametrize(
    "word", ["Disneyland", "Nandos", "Priya", "Didn", "", "#", "morning\nnoon"]
)
def test_a_word_not_on_the_list_is_not_ordinary(word: str) -> None:
    assert not is_ordinary(word)


def test_the_notice_travels_with_the_list() -> None:
    text = LIST_FILE.read_text(encoding="utf-8")
    assert "Copyright 2000-2026 by Kevin Atkinson" in text
    assert "rel-2026.02.25" in text


def test_the_list_is_whole() -> None:
    lines = LIST_FILE.read_text(encoding="utf-8").splitlines()
    assert 75_000 < sum(1 for line in lines if line and line[0] != "#") < 85_000


def test_without_its_list_the_app_does_not_start(tmp_path: Path) -> None:
    """Not at the first draft: there the failure looks like an AI provider's, after paid calls."""
    alone = shutil.copy(ordinary_words.__file__, tmp_path)
    with pytest.raises(FileNotFoundError):
        runpy.run_path(alone)
