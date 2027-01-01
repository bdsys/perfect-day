"""The list behind the word check: which words say nothing about a name (row 169)."""

import pytest

from app.services.ordinary_words import LIST_FILE, is_ordinary


@pytest.mark.parametrize(
    "word", ["Morning", "adventure", "Splashing", "Didn't", "Didn’t", "Let's", "Yesterday’s"]
)
def test_an_ordinary_word(word: str) -> None:
    assert is_ordinary(word)


@pytest.mark.parametrize("word", ["Grandma", "Uncle", "Cousins", "Coach", "Friends", "Mom’s"])
def test_a_person_is_not_ordinary(word: str) -> None:
    assert not is_ordinary(word)


@pytest.mark.parametrize("word", ["Two", "Three", "Dozen"])
def test_a_number_is_not_ordinary(word: str) -> None:
    assert not is_ordinary(word)


@pytest.mark.parametrize("word", ["Grace", "Rose", "Will", "River", "Willow", "Sky"])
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
